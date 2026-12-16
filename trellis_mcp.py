import hmac
import os
import re
import uuid

import modal

app = modal.App("trellis-mcp")
vol = modal.Volume.from_name("trellis-data", create_if_missing=True)
DATA = "/data"

gpu_image = (
    modal.Image.from_registry(
        "nvidia/cuda:11.8.0-devel-ubuntu22.04", add_python="3.11"
    )
    .apt_install("git", "build-essential", "ninja-build", "libgl1",
                 "libglib2.0-0", "libgomp1")
    .env({
        "CC": "gcc", "CXX": "g++", "CUDA_HOME": "/usr/local/cuda",
        "TORCH_CUDA_ARCH_LIST": "8.6", "FORCE_CUDA": "1", "MAX_JOBS": "4",
    })
    .pip_install("torch==2.4.0", "torchvision==0.19.0",
                 index_url="https://download.pytorch.org/whl/cu118")
    .pip_install("xformers==0.0.27.post2",
                 index_url="https://download.pytorch.org/whl/cu118")
    .pip_install(
        "setuptools<70", "wheel", "ninja", "numpy<2", "pillow", "imageio",
        "imageio-ffmpeg", "tqdm", "easydict", "opencv-python-headless<4.11",
        "scipy<1.14", "rembg==2.0.57", "onnxruntime<1.20", "trimesh",
        "open3d==0.18.0", "xatlas", "pyvista<0.45", "pymeshfix<0.17",
        "igraph", "transformers==4.46.3", "huggingface_hub<0.26",
        "plyfile", "spconv-cu118",
    )
    .run_commands(
        "pip install kaolin==0.17.0 -f https://nvidia-kaolin.s3.us-east-2."
        "amazonaws.com/torch-2.4.0_cu118.html",
        "pip install git+https://github.com/EasternJournalist/utils3d.git"
        "@9a4eb15e4021b67b12c460c7057d642626897ec8",
        "pip install --no-build-isolation "
        "git+https://github.com/NVlabs/nvdiffrast.git@v0.3.3",
        "git clone --recursive https://github.com/JeffreyXiang/diffoctreerast.git "
        "/tmp/dor && pip install --no-build-isolation /tmp/dor",
        "git clone https://github.com/autonomousvision/mip-splatting.git /tmp/mip "
        "&& pip install --no-build-isolation "
        "/tmp/mip/submodules/diff-gaussian-rasterization",
        "git clone --recursive https://github.com/microsoft/TRELLIS.git /opt/TRELLIS",
        "pip install 'numpy<2'",
    )
    .env({
        "PYTHONPATH": "/opt/TRELLIS", "ATTN_BACKEND": "xformers",
        "SPCONV_ALGO": "native", "HF_HOME": f"{DATA}/hf",
        "TORCH_HOME": f"{DATA}/torch", "U2NET_HOME": f"{DATA}/u2net",
        "TORCH_EXTENSIONS_DIR": f"{DATA}/torch_ext",
    })
)

web_image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "fastapi==0.115.14", "fastmcp==2.10.6", "pydantic==2.11.10"
)


def pick_simplify(mesh, target_faces=200_000):
    # UV unwrapping (xatlas) is very slow past ~250k faces and was hanging,
    # so keep about 200k faces whatever size the raw mesh is.
    n = int(mesh.faces.shape[0])
    r = max(0.5, min(0.95, 1 - target_faces / max(n, 1)))
    print(f"Mesh has {n} faces, simplify={r:.2f}")
    return r


def cutout_plain_background(img):
    """If the photo is on a plain white background, cut the object out
    ourselves. The AI remover was chopping off thin parts like leaves."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage as nd
    if img.mode == "RGBA" and img.getextrema()[3][0] < 255:
        return img  # already has transparency
    rgb = img.convert("RGB")
    a = np.asarray(rgb).astype(int)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    if (border.min(1) > 230).mean() < 0.9:
        return rgb  # not a plain white background, let TRELLIS handle it
    fg = (a.min(2) < 215) | ((a.max(2) - a.min(2)) > 75)
    fg = nd.binary_closing(fg, iterations=3)
    lab, n = nd.label(fg)
    if n == 0:
        return rgb
    fg = nd.binary_fill_holes(lab == (np.bincount(lab.ravel())[1:].argmax() + 1))
    if fg.mean() < 0.02:
        return rgb
    out = rgb.convert("RGBA")
    out.putalpha(Image.fromarray((fg * 255).astype("uint8")))
    print("Plain background detected, used own cutout")
    return out


@app.cls(image=gpu_image, gpu="A10G", volumes={DATA: vol}, timeout=1800,
         scaledown_window=120, max_containers=1)
class Trellis:
    @modal.enter()
    def load(self):
        from trellis.pipelines import TrellisImageTo3DPipeline
        self.pipe = TrellisImageTo3DPipeline.from_pretrained(
            "microsoft/TRELLIS-image-large")
        self.pipe.cuda()
        # isnet keeps fine detail (leaves, hair) better than the default u2net
        try:
            import rembg
            self.pipe.rembg_session = rembg.new_session("isnet-general-use")
        except Exception as e:
            print("isnet unavailable, using default remover:", e)

    @modal.method()
    def run(self, image_url: str, extra_image_urls: list = None,
            mirror_back: bool = False, seed: int = 1) -> str:
        import io
        import urllib.request
        from PIL import Image, ImageOps
        from trellis.utils import postprocessing_utils

        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read(20_000_001)
            if len(raw) > 20_000_000:
                raise ValueError("Image is over 20 MB: " + url)
            return cutout_plain_background(Image.open(io.BytesIO(raw)))

        imgs = [fetch(image_url)] + [fetch(u) for u in (extra_image_urls or [])]
        if mirror_back:
            imgs.append(ImageOps.mirror(imgs[0]))
        params = dict(seed=seed,
                      sparse_structure_sampler_params={"steps": 40, "cfg_strength": 8.5},
                      slat_sampler_params={"steps": 40, "cfg_strength": 4.0})
        print(f"Building from {len(imgs)} image(s), seed={seed}, mirror_back={mirror_back}")
        if len(imgs) == 1:
            out = self.pipe.run(imgs[0], **params)
        else:
            out = self.pipe.run_multi_image(imgs, mode="stochastic", **params)
        glb = postprocessing_utils.to_glb(
            out["gaussian"][0], out["mesh"][0],
            simplify=pick_simplify(out["mesh"][0]), texture_size=2048)
        name = f"{uuid.uuid4().hex}.glb"
        os.makedirs(f"{DATA}/out", exist_ok=True)
        glb.export(f"{DATA}/out/{name}")
        vol.commit()
        return name


@app.function(image=web_image, volumes={DATA: vol}, max_containers=1,
              secrets=[modal.Secret.from_local_environ(["MCP_KEY"])])
@modal.concurrent(max_inputs=20)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse
    from fastmcp import FastMCP
    from fastmcp.server.dependencies import get_http_request

    key = os.environ["MCP_KEY"]
    if len(key) < 16:
        raise RuntimeError("MCP_KEY must be at least 16 characters")

    mcp = FastMCP("TRELLIS")

    @mcp.tool
    def generate_3d(image_url: str, extra_image_urls: list[str] = [],
                    mirror_back: bool = False, seed: int = 1) -> str:
        """Start making a 3D model from a public https image URL.
        extra_image_urls: other views of the SAME object (back, sides) to
        guide the hidden parts. mirror_back: also use a left-right flipped
        copy of the main image as a stand-in back view; good for roughly
        symmetric things (trees, plants, vases, rocks), bad for things with a
        distinct back (faces, characters, cars). seed: change it to get a
        different guess for the hidden parts.
        Returns a job_id. Then call check_3d with it."""
        urls = [image_url] + list(extra_image_urls)
        if not all(u.startswith("https://") for u in urls):
            return "Please provide https:// image URLs."
        if len(urls) > 6:
            return "Use at most 6 images."
        call = Trellis().run.spawn(image_url, list(extra_image_urls),
                                   mirror_back, int(seed))
        return f"Started. job_id: {call.object_id}"

    @mcp.tool
    async def check_3d(job_id: str) -> str:
        """Check a job. Waits up to 40s. If still running, call again later.
        A first run can take over 10 minutes."""
        try:
            name = await modal.FunctionCall.from_id(job_id).get.aio(timeout=40)
        except TimeoutError:
            return "Still running. Check again in a minute."
        except Exception as e:
            return f"Job failed: {type(e).__name__}: {e}"
        host = get_http_request().headers["host"]
        return f"Done. Download: https://{host}/files/{name}"

    mcp_app = mcp.http_app(transport="streamable-http", stateless_http=True)
    api = FastAPI(lifespan=mcp_app.router.lifespan_context)

    @api.middleware("http")
    async def auth(request: Request, call_next):
        if not request.url.path.startswith("/files/"):
            got = request.headers.get("authorization", "")
            if not hmac.compare_digest(got.encode(), f"Bearer {key}".encode()):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        if request.scope["path"] == "/mcp": request.scope["path"] = "/mcp/"
        return await call_next(request)

    @api.get("/files/{name}")
    def files(name: str):
        if not re.fullmatch(r"[0-9a-f]{32}\.glb", name):
            return JSONResponse({"error": "not found"}, status_code=404)
        vol.reload()
        path = f"{DATA}/out/{name}"
        if not os.path.exists(path):
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path, media_type="model/gltf-binary", filename=name)

    api.mount("/", mcp_app)
    return api
