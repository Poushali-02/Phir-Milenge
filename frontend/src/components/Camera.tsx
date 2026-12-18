import { useEffect, useRef, useState } from "react";
import { openCamera, snapshot, stopStream } from "../media";

/** Convert an uploaded image file to a JPEG blob (max 1280px) so it matches camera captures. */
async function fileToJpeg(file: File): Promise<Blob> {
  const bmp = await createImageBitmap(file);
  const scale = Math.min(1, 1280 / Math.max(bmp.width, bmp.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bmp.width * scale);
  canvas.height = Math.round(bmp.height * scale);
  canvas.getContext("2d")!.drawImage(bmp, 0, 0, canvas.width, canvas.height);
  bmp.close();
  return new Promise((res, rej) =>
    canvas.toBlob((b) => (b ? res(b) : rej(new Error("Could not read image"))), "image/jpeg", 0.9)
  );
}

/** Live camera with a capture button plus file-upload fallback; returns a JPEG blob. */
export function Camera({ onCapture, facing = "environment" }: { onCapture: (b: Blob, url: string) => void; facing?: "environment" | "user" }) {
  const video = useRef<HTMLVideoElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let stream: MediaStream | null = null;
    openCamera(video.current!, facing).then((s) => (stream = s)).catch(() => setErr("Camera blocked. Allow camera access or upload a photo."));
    return () => stopStream(stream);
  }, [facing]);
  return (
    <div className="camera">
      {err ? <p className="error">{err}</p> : <video ref={video} muted playsInline />}
      <div className="row">
        <button className="big" disabled={!!err} onClick={async () => {
          const b = await snapshot(video.current!);
          onCapture(b, URL.createObjectURL(b));
        }}>📷 Take photo</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={async (e) => {
          const f = e.target.files?.[0];
          if (!f) return;
          try {
            const b = await fileToJpeg(f);
            onCapture(b, URL.createObjectURL(b));
          } catch { setErr("Could not read that image file."); }
        }} />
        <button className="big" type="button" onClick={() => fileRef.current?.click()}>📁 Upload photo</button>
      </div>
      <p className="muted">One clear photo of the face, good light, no sunglasses.</p>
    </div>
  );
}
