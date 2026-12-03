"""Run the Windows release over direct UDP and check its visible result."""
import ctypes
import io
import ipaddress
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

import pyautogui
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageGrab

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


def decode(path, label):
    data = Path(path).read_bytes()
    return CIPHER.decrypt(data[:12], data[12:], label)

def mask(image, box):
    points = set()
    crop = image.crop(box).convert("RGB")
    for y in range(crop.height):
        for x in range(crop.width):
            r, g, b = crop.getpixel((x, y))
            if r > 156 and g > 125 and r >= g and g >= b:
                points.add((x, y))
    return points

def similarity(expected, actual):
    best = 0.0
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            shifted = {(x + dx, y + dy) for x, y in actual}
            union = expected | shifted
            if union:
                best = max(best, len(expected & shifted) / len(union))
    return best

def entered_match(image):
    rgb = image.convert("RGB")
    # The result card can only pass if both text masks appear together.
    return (similarity(SCORE, mask(rgb, (350, 212, 450, 243))),
            similarity(GRADE, mask(rgb, (426, 156, 468, 177))))

def main():
    target = str(ipaddress.IPv4Address(os.environ["DIRECT_TARGET"].strip()))
    if not ipaddress.IPv4Address(target).is_global:
        raise RuntimeError("Expected a public IPv4 address")
    ctypes.windll.user32.SetProcessDPIAware()
    pyautogui.FAILSAFE = False
    build = decode("private-payload/windows.enc", b"windows-build")
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        with ZipFile(io.BytesIO(build)) as archive:
            for name in ("CookBattle.exe", "CookBattle.pck"):
                with archive.open(name) as src, (folder / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
        process = subprocess.Popen([str(folder / "CookBattle.exe"), "--resolution", "800x450", "--position", "40,60"],
                                   cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(45):
                rect = window_rect(process.pid)
                if rect:
                    break
                if process.poll() is not None:
                    raise RuntimeError("Windows build exited before opening its window")
                time.sleep(1)
            else:
                raise RuntimeError("Windows game window missing")
            time.sleep(4)
            hwnd, x, y, w, h = rect
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            pyautogui.click(x + int(w * 0.620), y + int(h * 0.612))
            pyautogui.hotkey("ctrl", "a")
            pyautogui.write(target, interval=0.06)
            pyautogui.press("enter")
            print("Windows release entered the Mac public IPv4 in the game join box.", flush=True)
            time.sleep(9)
            pyautogui.keyDown("d")
            time.sleep(0.5)
            pyautogui.keyUp("d")
            best = (0.0, 0.0)
            for _ in range(82):
                if process.poll() is not None:
                    raise RuntimeError("Windows game exited during the match")
                frame = ImageGrab.grab(bbox=(x, y, x + w, y + h)).resize((800, 450))
                score, grade = entered_match(frame)
                if min(score, grade) > min(best):
                    best = (score, grade)
                if score >= 0.82 and grade >= 0.80:
                    print(f"PASS: Windows result shows 100 points and S+ (score match {score:.2f}, grade match {grade:.2f}).", flush=True)
                    return
                time.sleep(1)
            raise RuntimeError(f"Windows 100-point/S+ result was not detected. Best score/grade mask overlap: {best}")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

if __name__ == "__main__":
    CIPHER = AESGCM(bytes.fromhex(os.environ["TEST_DATA_KEY"]))
    reference = Image.open(io.BytesIO(decode("private-payload/result-reference.enc", b"result-reference"))).convert("RGB")
    SCORE = mask(reference, (350, 212, 450, 243))
    GRADE = mask(reference, (426, 156, 468, 177))
    assert len(SCORE) > 100 and len(GRADE) > 20
    main()
