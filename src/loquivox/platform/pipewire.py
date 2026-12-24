"""
Meeting capture under PipeWire: one ``pw-record`` per track, raw samples on a pipe.

Nothing here goes through ``AudioService`` or ``media``: a capture opened this
way changes no volume and no stream of the call.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Optional

from loquivox.platform.base import LoopbackCaptureBackend


class PipeWireCapture(LoopbackCaptureBackend):
    """
    No ``--target``: WirePlumber links each recorder to the default source or,
    with ``stream.capture.sink``, to the monitor of the default output, and moves
    it when the default changes or a headset goes and comes back.
    """

    def open(self, output: bool, rate: int) -> Optional[subprocess.Popen]:
        binary = shutil.which("pw-record")
        if binary is None:
            return None
        props = {
            # Ours: media.mic_busy and the ducking skip these streams.
            "application.name": "Loquivox",
            "application.id": "loquivox",
            "node.name": f"loquivox-meeting-{'others' if output else 'me'}",
            # A mute, a volume or a target remembered for "Loquivox" never applies here.
            "state.restore-props": False,
            "state.restore-target": False,
            # No output to listen to: wait for one, neither give up nor take another node.
            "node.dont-fallback": output,
            "node.linger": True,
        }
        if output:
            props["stream.capture.sink"] = True
        cmd = [binary, "--raw", "--rate", str(rate), "--channels", "1", "--format", "s16",
               "-P", json.dumps(props), "-"]
        leash = shutil.which("setpriv")  # a recorder must not outlive the app
        if leash:
            cmd = [leash, "--pdeathsig", "TERM", *cmd]
        return subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "PIPEWIRE_PROPS": json.dumps(props)})
