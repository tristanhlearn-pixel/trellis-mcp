import hmac
import os
import re
import uuid

import modal

# TRELLIS.2 (microsoft/TRELLIS.2-4B) image-to-3D, served to Claude over MCP.
app = modal.App("trellis-mcp")
vol = modal.Volume.from_name("trellis-data", create_if_missing=True)
DATA = "/data"
TRELLIS2_COMMIT = "75fbf0183001ed9876c8dbb35de6b68552ee08bd"
FLASH_ATTN_WHEEL = (
    "https://github.com/Dao-AILab/flash-attention/releases/download/v2.7.4.post1/"
    "flash_attn-2.7.4.post1+cu12torch2.6cxx11abiFALSE-cp311-cp311-linux_x86_64.whl")

gpu_image = (
    modal.Image.from_registry(
        "nvidia/cuda:12.4.1-devel-ubuntu22.04", add_python="3.11"
    )
    .apt_install("git", "build-essential", "ninja-build", "libgl1",
                 "libglib2.0-0", "libgomp1", "libjpeg-dev")
    .env({
        "CC": "gcc", "CXX": "g++", "CUDA_HOME": "/usr/local/cuda",
        "TORCH_CUDA_ARCH_LIST": "8.9", "FORCE_CUDA": "1", "MAX_JOBS": "4",
    })
    .pip_install("torch==2.6.0", "torchvision==0.21.0",
                 index_url="https://download.pytorch.org/whl/cu124")
    .pip_install(
        "setuptools>=64", "wheel", "ninja", "numpy<2", "pillow", "imageio",
        "imageio-ffmpeg", "tqdm", "easydict", "opencv-python-headless<4.11",
        "trimesh", "transformers==4.56.2", "huggingface_hub", "safetensors",
        "accelerate", "pandas", "lpips", "zstandard", "kornia", "timm",
        "einops", "plyfile", "scipy",
    )
    .pip_install(FLASH_ATTN_WHEEL)
    .run_commands(
        "pip install git+https://github.com/EasternJournalist/utils3d.git"
        "@9a4eb15e4021b67b12c460c7057d642626897ec8",
        "git clone -b v0.4.0 https://github.com/NVlabs/nvdiffrast.git /tmp/ext/nvdiffrast"
        " && pip install /tmp/ext/nvdiffrast --no-build-isolation",
        "git clone -b renderutils https://github.com/JeffreyXiang/nvdiffrec.git /tmp/ext/nvdiffrec"
        " && pip install /tmp/ext/nvdiffrec --no-build-isolation",
        "git clone --recursive https://github.com/JeffreyXiang/CuMesh.git /tmp/ext/CuMesh"
        " && pip install /tmp/ext/CuMesh --no-build-isolation",
        "git clone --recursive https://github.com/JeffreyXiang/FlexGEMM.git /tmp/ext/FlexGEMM"
        " && pip install /tmp/ext/FlexGEMM --no-build-isolation",
        "git clone https://github.com/microsoft/TRELLIS.2.git /opt/TRELLIS2"
        f" && cd /opt/TRELLIS2 && git checkout {TRELLIS2_COMMIT}"
        " && git submodule update --init --recursive"
        " && pip install /opt/TRELLIS2/o-voxel --no-build-isolation",
    )
    .env({
        "PYTHONPATH": "/opt/TRELLIS2", "HF_HOME": f"{DATA}/hf",
        "TORCH_HOME": f"{DATA}/torch",
        "TORCH_EXTENSIONS_DIR": f"{DATA}/torch_ext",
        "OPENCV_IO_ENABLE_OPENEXR": "1",
        "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
    })
)

web_image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "fastapi==0.115.14", "fastmcp==2.10.6", "pydantic==2.11.10"
)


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


@app.cls(image=gpu_image, gpu="L40S", volumes={DATA: vol}, timeout=1800,
         scaledown_window=120, max_containers=1,
         secrets=[modal.Secret.from_local_environ(["HF_TOKEN"])])
class Trellis:
    @modal.enter()
    def load(self):
        from trellis2.pipelines import rembg as rb
        from trellis2.pipelines import Trellis2ImageTo3DPipeline
        # The default remover (briaai/RMBG-2.0) is gated and non-commercial;
        # use the open BiRefNet weights instead.
        orig_init = rb.BiRefNet.__init__

        def open_init(self_, model_name=None):
            orig_init(self_, "ZhengPeng7/BiRefNet")
        rb.BiRefNet.__init__ = open_init
        self.pipe = Trellis2ImageTo3DPipeline.from_pretrained(
            "microsoft/TRELLIS.2-4B")
        self.pipe.cuda()
        vol.commit()  # keep downloaded weights for next time

    @modal.method()
    def run(self, image_url: str, seed: int = 1,
            high_detail: bool = False) -> str:
        import io
        import urllib.request
        import o_voxel
        from PIL import Image

        req = urllib.request.Request(image_url,
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read(20_000_001)
        if len(raw) > 20_000_000:
            raise ValueError("Image is over 20 MB")

        img = cutout_plain_background(Image.open(io.BytesIO(raw)))
        ptype = "1536_cascade" if high_detail else "1024_cascade"
        print(f"Generating: seed={seed}, pipeline={ptype}")
        mesh = self.pipe.run(img, seed=seed, pipeline_type=ptype)[0]
        mesh.simplify(16777216)  # nvdiffrast limit
        glb = o_voxel.postprocess.to_glb(
            vertices=mesh.vertices, faces=mesh.faces,
            attr_volume=mesh.attrs, coords=mesh.coords,
            attr_layout=mesh.layout, voxel_size=mesh.voxel_size,
            aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
            decimation_target=500000, texture_size=2048,
            remesh=True, remesh_band=1, remesh_project=0, verbose=True)
        name = f"{uuid.uuid4().hex}.glb"
        os.makedirs(f"{DATA}/out", exist_ok=True)
        glb.export(f"{DATA}/out/{name}", extension_webp=True)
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
    def generate_3d(image_url: str, seed: int = 1, high_detail: bool = False) -> str:
        """Start making a 3D model (TRELLIS.2) from a public https image URL.
        seed: change it to get a different guess for the hidden back/sides.
        high_detail: finer geometry (1536 resolution), slower and costs more.
        Returns a job_id. Then call check_3d with it."""
        if not image_url.startswith("https://"):
            return "Please provide an https:// image URL."
        call = Trellis().run.spawn(image_url, int(seed), bool(high_detail))
        return f"Started. job_id: {call.object_id}"

    @mcp.tool
    async def check_3d(job_id: str) -> str:
        """Check a job. Waits up to 40s. If still running, call again later.
        The very first run downloads the models and can take 15+ minutes."""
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
