# Semantic File Search

Semantic File Search is a local desktop app for finding your files by meaning, not just by filename.

It uses a lightweight Qt interface and local embeddings so you can search your own folders with natural language.

## Screenshots

### Text Results

![Text results example](assets/text%20example.png)

### Image Results

![Image results example](assets/image%20example.png)

### Settings

![Settings example](assets/settings%20example.png)

## What It Does

- Lets you add one or more search locations.
- Scans and stores supported files in a local SQLite database.
- Embeds content and returns semantically similar files.
- Shows separate text and image result sections for faster browsing.

## Model Setup (Current)

The app currently uses two models:

- `intfloat/e5-small-v2`: used for text embeddings and text semantic retrieval.
- `clip-ViT-B-32`: used for image-space embeddings and image semantic retrieval.

## Run Locally

These scripts create a local `.venv`, install dependencies, and run the app.

### Linux

```bash
bash scripts/run_linux.sh
```

### macOS

```bash
bash scripts/run_macos.sh
```

The first run also creates a Desktop launcher:

- `~/Desktop/Semantic File Search.command`

Optional keyboard shortcut on macOS:

1. Open `Shortcuts` and create a new shortcut (for example, `Launch Semantic File Search`).
2. Add a `Run Shell Script` action with:

```bash
bash "$HOME/Desktop/Semantic File Search.command"
```

3. Open `System Settings` -> `Keyboard` -> `Keyboard Shortcuts` -> `Services` (or `App Shortcuts` depending on macOS version) and assign a key combination to that shortcut.

### Windows (PowerShell)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_windows.ps1
```

## Tech Notes

- UI: `PySide6` (with `PyQt6` fallback)
- Storage: SQLite + `sqlite-vec`
- Entry command: `semantic-file-search`

## Contributing

Contributions are welcome.

One especially valuable contribution would be finding a single model that can handle text, image, audio, and video in one shared embedding space while still being fast to load and fast to run on laptops without a GPU. That would make this project much easier to use day-to-day.

If you have ideas in that direction, please open an issue or PR.
