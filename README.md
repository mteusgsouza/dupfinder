# DupFinder

Find duplicate photos and screenshots in a folder, see which ones are worth keeping, and send the rest to the Recycle Bin. Nothing is deleted without your confirmation, and your images never leave your computer.

**Portable version for Windows:** [download `DupFinder.exe`](https://github.com/mteusgsouza/dupfinder/releases/latest) and open it, no installation.

![Groups of similar images, with the ones marked for removal crossed out in red](docs/screenshot.png)

## What it does

### Finds
- **Duplicates:** identical files, as well as the same image renamed, resized, recompressed, or converted to another format
- **Photos of the same scene:** groups sequences of photos and screenshots with small differences between them
- **Three similarity levels:** copies only, very similar, or similar
- **Dual-monitor screenshots:** compares each half separately

### Helps you choose
- **Suggests which one to keep:** considers resolution, sharpness, and file size, and shows the reason
- **Full-screen comparison:** switches between the images in a group in the same position, with zoom, so the differences stand out

### Cleans up and edits
- **Reversible removal:** images go to the Windows Recycle Bin, always with confirmation
- **Lossless cropping:** for PNG and JPEG, with locked aspect ratio and preserved metadata
- **Running total:** shows how many images and how much space you have already sent to the Recycle Bin

**Supported formats:** JPG, PNG, WebP, GIF, BMP, TIFF, AVIF, and HEIC

**Languages:** English and Brazilian Portuguese. DupFinder follows the Windows language, and you can change it on the start screen.

## Requirements

- Windows 10 or 11 (64-bit)
- [WebView2](https://developer.microsoft.com/microsoft-edge/webview2/), already included in Windows 11

## How to use

1. Download `DupFinder.exe` from the [latest release](https://github.com/mteusgsouza/dupfinder/releases/latest) and open it. If SmartScreen shows "Windows protected your PC", click **More info > Run anyway**.
2. Choose a folder and click **Find duplicates**. Subfolders are included by default.
3. Review the groups. The first image in each group is the suggested one to keep, and the ones crossed out in red are marked for removal. Click an image to mark or unmark it.
4. Not sure? Click **Compare** to see the images in full screen.
5. Click **Move to Recycle Bin** and confirm. Disk space is freed when you empty the Recycle Bin.

### What comes pre-marked

| Type | Meaning | Marked for removal? |
|---|---|---|
| Identical file | Same content, byte by byte | Yes |
| Same image | Different resolution, compression, sharpness, or format | Yes |
| Similar | Same scene: photo or screenshot sequences, slight crop, added caption | No, you decide |

### Similarity levels

| Level | Groups together |
|---|---|
| **Copies only** | The same image, in any size or format |
| **Very similar** (default) | Copies and nearly identical images, such as back-to-back screenshots |
| **Similar** | Copies and images with larger differences |

For large folders, start with **Copies only**, clean up, and then switch to **Very similar**.

### Keyboard shortcuts

| Key | Comparing | Cropping |
|---|---|---|
| Arrows | Previous or next image | Move the area |
| Shift + arrows | | Resize the area |
| D or Space | Mark or unmark the image | |
| P | | Next aspect ratio |
| Esc | Close | Cancel |

## Cropping

Open an image with **Compare**, click **Crop**, and drag to select the part you want to keep.

- **Aspect ratios:** free, original, 16:9, 9:16, 4:3, 1:1, and 4:5
- **Dual-monitor screenshots:** **Left screen** and **Right screen** select one half
- **Save as copy:** creates `name - crop.ext` in the same folder and keeps the original
- **Replace original:** keeps the file name and moves the original to the Recycle Bin as `name - original.ext`

PNG files can be cropped at any position. In JPEG files, the start of the crop snaps to 8 or 16 px steps, which avoids recompressing the image. Other formats, animations, and photos with embedded HDR or video can't be cropped.

Dates, color profile, DPI, and camera data are preserved. The result is compared with the original before saving.

## How it decides

**Copies.** Identical files are matched by content. For the rest, small versions of each image are compared first, and the candidates are then checked block by block at a higher resolution. This keeps apart images with the same layout but different content, such as two receipts from the same bank.

**Similar images.** Each image is compared against what is usual in that folder. In screenshots of the same stream or game, the scenery repeats, so two images are only grouped when they are much closer to each other than the rest. Images saved a few seconds apart get a more flexible limit.

**Which one to keep.** Among copies, in this order: highest resolution, sharpest (PNG, BMP, and TIFF), largest file, name without a copy suffix such as "(1)", oldest file. Among similar images of the same size, the one closest to the others in the group.

## Good to know

- USB drives and network folders have no Recycle Bin. Images from them go to a `_DupFinder_removed` folder inside the chosen folder (`_DupFinder_removidas` in Portuguese).
- Files changed after the scan are not touched. The same goes for a copy whose original is no longer in the folder.
- To reset the running total, close the program and delete `%LOCALAPPDATA%\DupFinder\historico.json`.

## Limitations

- No support for video or RAW photos
- Mirrored, rotated, or heavily cropped images (more than about 10%) are not detected
- Black-and-white versions or images with very different brightness may be missed
- Game screens that differ only in numbers or text may be grouped as similar

## Development

Python backend using `http.server`, with no framework. HTML, CSS, and JavaScript frontend, with no build step. The executable uses pywebview for the window and PyInstaller for packaging.

Requires [Python](https://www.python.org/downloads/) 3.12 or later.

```powershell
git clone https://github.com/mteusgsouza/dupfinder.git
```

Run `DupFinder.bat`. On the first run it creates the `.venv` and installs the dependencies, then opens the interface in the browser.

| Path | Contents |
|---|---|
| `dupfinder/engine.py` | Reading, comparison, and selection. Limits are in `COPY`, `LEVELS`, and `CLOSE_BLOCK` |
| `dupfinder/scene.py` | Scene grouping |
| `dupfinder/server.py` | Local server and API, bound to `127.0.0.1` |
| `dupfinder/web/` | Interface |
| `dupfinder/web/texts.js` | All interface text, in both languages |
| `dupfinder/language.py` | Language setting and server messages |
| `dupfinder/window.py` | Executable window |
| `dupfinder/crop.py` | Lossless cropping |
| `dupfinder/saving.py` | Saving and replacing files |
| `dupfinder/trash.py` | Recycle Bin and `_DupFinder_removed` |
| `exe/` | Executable build |

Run from the terminal:

```powershell
.venv\Scripts\python -m dupfinder
```

| Option | Description |
|---|---|
| `--port` | Server port (default: 8765) |
| `--no-browser` | Don't open the browser |
| `--history` | Path to the running total file. The language setting is saved next to it |

Run the tests:

```powershell
.venv\Scripts\python -m unittest
```

Build the executable:

```powershell
.venv\Scripts\python -m pip install -r exe\requirements.txt
```

```powershell
.venv\Scripts\python exe\build.py
```

The output goes to `dist`: `DupFinder.exe` and `LICENSES.txt`, which must be distributed together.

## License

The code is under the [MIT](LICENSE) license.

The executable bundles libheif and libde265 (LGPL-3.0) and x265 (GPL-2.0), used to read HEIC, and is distributed under the GPL. The full licenses are in `LICENSES.txt`, in the release.
