# NULL//STRIKE

A first-person wave shooter with a binary / matrix look. Built with Three.js, no build step.

## Play
GitHub Pages: Settings -> Pages -> Deploy from branch `main` / root.
Locally: `npx serve .` (or `python3 -m http.server`) and open the printed address.

## Controls
WASD move, Shift sprint, Space jump, Mouse aim, LMB fire, RMB aim down sights, R reload,
Q Overclock (slows enemies to 25% for 5s; kills charge it).

## Layout
- `index.html` - HUD and menus
- `src/main.js` - the whole game (world, player, weapon, enemies, waves, audio)
- `assets/` - put your textures/models here; the game currently generates its own binary textures
