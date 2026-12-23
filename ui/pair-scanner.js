/* Pairing QR photos stay on the phone. jsQR is bundled locally (Apache-2.0). */
"use strict";
window.JarvisPairScanner = {
  pairingKey(text, current = location.href) {
    try {
      const url = new URL(text), home = new URL(current);
      // Do not navigate a decoded URL, or send a key to another server.
      if (url.origin !== home.origin || url.pathname !== home.pathname ||
          url.search || url.username || url.password ||
          !/^#[A-Za-z0-9_-]{24}$/.test(url.hash)) return null;
      return url.hash.slice(1);
    } catch { return null; }
  },
  attach(pair) {
    const button = document.getElementById("scan");
    const input = document.getElementById("scan-file");
    const status = document.getElementById("scan-status");
    const message = (text) => { status.textContent = text; };
    button.onclick = () => {
      input.value = "";
      message("Take a picture of the PC’s QR code, or cancel to return here.");
      input.click();
    };
    input.oncancel = () => message("Camera cancelled. You can scan again whenever you’re ready.");
    input.onchange = async () => {
      const file = input.files && input.files[0];
      if (!file) { message("No picture selected. Tap Scan pairing code to try again."); return; }
      button.disabled = true;
      message("Reading the pairing code on this phone…");
      let objectUrl, image, canvas;
      try {
        if (file.size > 20 * 1024 * 1024) throw new Error("large");
        objectUrl = URL.createObjectURL(file);
        image = new Image();
        await new Promise((resolve, reject) => {
          image.onload = resolve; image.onerror = reject; image.src = objectUrl;
        });
        canvas = document.createElement("canvas");
        const context = canvas.getContext("2d", { willReadFrequently: true });
        let code;
        for (const limit of [1200, 2400]) {
          const scale = Math.min(1, limit / Math.max(image.naturalWidth, image.naturalHeight));
          canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
          canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
          context.drawImage(image, 0, 0, canvas.width, canvas.height);
          const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
          code = jsQR(pixels.data, pixels.width, pixels.height);
          if (code) break;
        }
        if (!code) {
          message("No QR code found. Try again with the whole code in focus, closer and without glare.");
          return;
        }
        const key = this.pairingKey(code.data);
        if (!key) {
          message("That isn’t a pairing code for this JARVIS address. Open Settings → Phone on this PC and scan its fresh code.");
          return;
        }
        message("Code found. Pairing with JARVIS…");
        if (!await pair(key)) message("Couldn’t pair. Show a fresh code in Settings → Phone, check the same Wi-Fi, then scan again.");
      } catch {
        message("Couldn’t read that picture. Try a clear camera photo of the QR code (under 20 MB).");
      } finally {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        if (image) image.src = "";
        if (canvas) { canvas.width = 0; canvas.height = 0; }
        input.value = "";
        button.disabled = false;
      }
    };
  }
};
