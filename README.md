# Airport Security CAVE Scene

Interactive airport security checkpoint scene for the ApproachA / CAVE XR editor.

## Open online

GitHub Pages link (after Pages is enabled):

`https://leongao05.github.io/airport-security-cave/`

Or open the editor directly:

`https://leongao05.github.io/airport-security-cave/cave-xr-editor.html?project=airport_security_front.json`

## Keyboard scenarios

- **A / B / C** — bag inspection messages
- **D** — boarding gate closed blackout
- **E** — 5-minute countdown to the right of Security Check
- **X** — dismiss speech bubble
- **R** — reset

## Local HTTPS (Quest / WebXR)

```bash
python3 server.py 8444 -f cave-xr-editor.html
```

Then open `https://localhost:8444/?project=airport_security_front.json`.
