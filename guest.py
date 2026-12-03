"""Windows GUI smoke test for an authenticated private game delivery endpoint."""
import asyncio
import ctypes
import io
import os
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pathlib import Path
from zipfile import ZipFile
from aiohttp import ClientSession, ClientTimeout, WSMsgType
from PIL import ImageGrab
import pyautogui

BASE = os.environ["TEST_ENDPOINT"].rstrip("/")
HEADERS = {"Authorization": "Bearer " + os.environ["TEST_KEY"]}
CIPHER = AESGCM(bytes.fromhex(os.environ["TEST_DATA_KEY"]))
origin = urlsplit(BASE)
if origin.scheme != "https" or not origin.hostname or not origin.hostname.endswith((".trycloudflare.com", ".lhr.life", ".lhr.rocks")):
    raise SystemExit("Expected the temporary HTTPS test endpoint")

class GuestUDP(asyncio.DatagramProtocol):
    def __init__(self, queue):
        self.queue = queue
        self.game_address = None
    def datagram_received(self, data, address):
        self.game_address = address
        if not self.queue.full():
            self.queue.put_nowait(data)

def window_rect(pid):
    user32 = ctypes.windll.user32
    from ctypes import wintypes
    found = []
    callback_t = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    @callback_t
    def callback(hwnd, unused):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            rect = wintypes.RECT()
            if user32.GetClientRect(hwnd, ctypes.byref(rect)) and rect.right > 500:
                p = wintypes.POINT(0,0)
                user32.ClientToScreen(hwnd, ctypes.byref(p))
                found.append((hwnd, p.x, p.y, rect.right, rect.bottom))
        return True
    user32.EnumWindows(callback, 0)
    return found[0] if found else None

async def main():
    ctypes.windll.user32.SetProcessDPIAware()
    pyautogui.FAILSAFE = False
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue(maxsize=256)
    transport, udp = await loop.create_datagram_endpoint(lambda: GuestUDP(queue), local_addr=("127.0.0.1", 24565))
    async with ClientSession(headers=HEADERS, timeout=ClientTimeout(total=95)) as http:
        sealed = Path("private-payload/windows.enc").read_bytes()
        zip_data = CIPHER.decrypt(sealed[:12], sealed[12:], b"windows-build")
        print("Authenticated private encrypted build verified.", flush=True)
        with tempfile.TemporaryDirectory() as folder:
            with ZipFile(io.BytesIO(zip_data)) as archive:
                for name in ("CookBattle.exe", "CookBattle.pck"):
                    with archive.open(name) as source, open(Path(folder) / name, "wb") as target:
                        shutil.copyfileobj(source, target)
            async with http.ws_connect(BASE + "/udp", heartbeat=15, max_msg_size=4096) as ws:
                async def outbound():
                    while True:
                        await ws.send_bytes(await queue.get())
                async def inbound():
                    async for msg in ws:
                        if msg.type == WSMsgType.BINARY and udp.game_address:
                            transport.sendto(msg.data, udp.game_address)
                tasks = [asyncio.create_task(outbound()), asyncio.create_task(inbound())]
                process = subprocess.Popen([str(Path(folder) / "CookBattle.exe"), "--resolution", "800x450", "--position", "40,60"], cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                async def screenshot(name, rect):
                    _, x, y, w, h = rect
                    image = ImageGrab.grab(bbox=(x,y,x+w,y+h))
                    buffer = io.BytesIO()
                    image.save(buffer, "PNG")
                    nonce = os.urandom(12)
                    data = nonce + CIPHER.encrypt(nonce, buffer.getvalue(), name.encode("ascii"))
                    async with http.post(BASE + "/evidence/" + name, data=data) as response:
                        response.raise_for_status()
                try:
                    rect = None
                    for _ in range(45):
                        rect = window_rect(process.pid)
                        if rect:
                            break
                        if process.poll() is not None:
                            raise RuntimeError("Windows executable exited before opening a visible window")
                        await asyncio.sleep(1)
                    if not rect:
                        raise RuntimeError("Windows executable did not open a visible window")
                    await asyncio.sleep(4)
                    await screenshot("menu.png", rect)
                    print("Windows executable opened a visible game window.", flush=True)
                    hwnd, x, y, w, h = rect
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                    pyautogui.click(x + int(w * 0.620), y + int(h * 0.612))
                    pyautogui.write("127.0.0.1", interval=0.08)
                    pyautogui.press("enter")
                    await asyncio.sleep(3)
                    await screenshot("lobby.png", rect)
                    print("Game join input sent.", flush=True)
                    await asyncio.sleep(8)
                    pyautogui.keyDown("d")
                    await asyncio.sleep(0.5)
                    pyautogui.keyUp("d")
                    await screenshot("play.png", rect)
                    await asyncio.sleep(25)
                    await screenshot("result.png", rect)
                    await asyncio.sleep(9)
                    await screenshot("late.png", rect)
                    if not udp.game_address:
                        raise RuntimeError("Windows did not emit game UDP traffic")
                    print("Windows x64 executable opened, sent UDP, and returned game screenshots privately.")
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=10)
                    for task in tasks:
                        task.cancel()
    transport.close()

if __name__ == "__main__":
    asyncio.run(main())
