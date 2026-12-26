# Dolphin Studio

A lightweight desktop sticker-printing app and HTTP API for compatible 384-pixel Bluetooth thermal printers.

Dolphin Studio combines a Tkinter preview/editor with a Flask dashboard and print API. It uses **Bleak** for Bluetooth Low Energy, **Pillow** for image processing, and **Flask** for the web interface.

## Features

- Name each desktop print job with the **Print Name** field; the name appears in live status and print history.
- Choose **Rectangle** or **Circle** sticker layout. Circle mode fits the design inside a round 384px print area with white corners; use pre-cut round labels.
- Print centered text stickers.
- Load and preview image files before printing.
- Convert images to black and white, with optional dithering and contrast adjustment.
- Adjust printhead heat time.
- Send print jobs over Bluetooth Low Energy.
- View live printer/print status in a browser.
- Submit text, image, and paper-feed jobs over HTTP.
- One print job at a time; concurrent submissions receive HTTP 409.

## Requirements

- Python 3.10 or newer recommended.
- A Bluetooth adapter supported by Bleak.
- A compatible BLE thermal printer using the supported ESC/POS-style raster command set and write characteristic.
- Windows, Linux, or macOS. Bluetooth permissions and Tkinter availability depend on the operating system.

## Install

Clone the repository:

```bash
git clone https://github.com/themasteroflinux/dolphin-studio.git
cd dolphin-studio
```

Create and activate a virtual environment (recommended), then install dependencies:

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
source .venv/bin/activate
```

Install packages:

```bash
python -m pip install -r requirements.txt
```

On Linux, you may also need the system Tkinter package (for example, `python3-tk`) and Bluetooth permissions/services configured.

## Run

Turn on and pair/enable your printer as required by your operating system, then run:

```bash
python dolphin_printer_server.py
```

The desktop window opens, and the web dashboard/API starts on port **8765**.

Open the dashboard on the same computer:

- http://localhost:8765/

To access it from another device on your LAN, use the computer's local IP address, for example `http://192.168.1.50:8765/`.

Set a different bind address or port with environment variables:

- `PRINTER_API_HOST` (default: `0.0.0.0`)
- `PRINTER_API_PORT` (default: `8765`)

## HTTP API

All print requests are queued in a single background worker. A successful submission returns HTTP **202**; if another job is already printing, the API returns **409**.

### Get current status

```http
GET /api/status
```

Returns JSON containing printer address, online/connection state, printing state, status text, progress, current/last job, last successful print time, last error, and update time.

### Get printer information

```http
GET /api/printer
```

### Print text

```http
POST /api/print/text
Content-Type: application/json
```

Example body:

```json
{
  "text": "Hello from Dolphin Studio!",
  "font_size": 40,
  "heat_time": 128,
  "contrast": 1.0,
  "dither": false,
  "job_name": "Greeting sticker"
}
```

Example with curl:

```bash
curl -X POST http://localhost:8765/api/print/text \
  -H "Content-Type: application/json" \
  -d '{"text":"Hello from Dolphin Studio!","job_name":"Greeting"}'
```

Optional JSON fields: `font_size`, `heat_time`, `contrast`, `dither`, `job_name`, and `address`. Set `shape` to `circle` for a circular layout; the default is `rectangle`.

### Print an image

```http
POST /api/print/image
Content-Type: multipart/form-data
```

The uploaded image must use the multipart field name `file`.

Example:

```bash
curl -X POST http://localhost:8765/api/print/image \
  -F "file=@sticker.png" \
  -F "job_name=Logo sticker" \
  -F "dither=true"
```

Optional form fields: `heat_time`, `contrast`, `dither`, `job_name`, and `address`. Set `shape=circle` for a circular layout; the default is `rectangle`.

### Feed paper

```http
POST /api/feed
Content-Type: application/json
```

Example:

```bash
curl -X POST http://localhost:8765/api/feed \
  -H "Content-Type: application/json" \
  -d '{}'
```

Optional JSON field: `address`.

## Printer compatibility and configuration

The default printer address and GATT write characteristic are configured near the top of `dolphin_printer_server.py`:

- Default Bluetooth address: `26:00:04:00:7C:BB`
- Write characteristic: `49535343-8841-43f4-a8d4-ecbe34729bb3`
- Raster width: `384` pixels

Change these constants for a compatible printer with different settings. This project is currently configured around the HB-7CBB printer used during development; compatibility with other models is not guaranteed.

## Security warning

**The HTTP API has no authentication.** By default it binds to `0.0.0.0`, meaning other devices that can reach the computer may be able to view status and submit print jobs. Use it only on a trusted private network. Do not expose port 8765 directly to the public internet. For local-only use, set `PRINTER_API_HOST=127.0.0.1`.

## Troubleshooting

- **Printer not found:** Turn it on, check Bluetooth is enabled, verify the address, and make sure another app is not holding the connection.
- **Bluetooth permission errors:** Check OS Bluetooth permissions and Linux service/group permissions.
- **Tkinter missing:** Install your OS's Tkinter package.
- **Print fails or output is garbled:** Confirm the printer supports the configured GATT characteristic and raster command format. Try a lower heat time if the paper becomes too dark.

## Contributing

Issues and pull requests are welcome. Please include your operating system, Python version, printer model, and relevant error output when reporting a problem.

## Acknowledgements

Created to make Bluetooth thermal sticker printing and printer status integration easier to reuse.
