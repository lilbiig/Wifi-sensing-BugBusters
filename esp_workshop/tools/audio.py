"""Komunikaty głosowe i dźwięki przy nagrywaniu (macOS: say/afplay, Linux: spd-say/espeak-ng/paplay)."""
import os
import shutil
import subprocess
import sys


class Audio:
    """macOS: say (głos Zosia) + dźwięki systemowe. Linux: spd-say / espeak-ng + paplay,
    a jeśli ich brak — dzwonek terminala."""
    LINUX_SOUNDS = {"Tink": "audio-volume-change", "Ping": "bell", "Glass": "complete"}

    def __init__(self, enabled):
        self.enabled = enabled
        self.tts = None
        self.player = None
        if not enabled:
            return
        if sys.platform == "darwin" and shutil.which("say"):
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
            self.tts = ["say"] + (["-v", "Zosia"] if "Zosia" in out else [])
            self.player = "afplay"
        else:
            if shutil.which("spd-say"):
                self.tts = ["spd-say", "-w", "-l", "pl"]
            elif shutil.which("espeak-ng"):
                self.tts = ["espeak-ng", "-v", "pl"]
            elif shutil.which("espeak"):
                self.tts = ["espeak", "-v", "pl"]
            if shutil.which("paplay") and os.path.isdir("/usr/share/sounds/freedesktop/stereo"):
                self.player = "paplay"

    def say(self, text, wait=False):
        if not (self.enabled and self.tts):
            return
        p = subprocess.Popen(self.tts + [text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            p.wait()

    def sound(self, name):
        if not self.enabled:
            return
        if self.player == "afplay":
            path = f"/System/Library/Sounds/{name}.aiff"
        elif self.player == "paplay":
            path = f"/usr/share/sounds/freedesktop/stereo/{self.LINUX_SOUNDS.get(name, 'bell')}.oga"
        else:
            print("\a", end="", flush=True)
            return
        subprocess.Popen([self.player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


