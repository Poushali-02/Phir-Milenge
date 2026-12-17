import { useEffect, useRef, useState } from "react";
import { openCamera, snapshot, stopStream } from "../media";

/** Live camera with a capture button; returns a JPEG blob. */
export function Camera({ onCapture, facing = "environment" }: { onCapture: (b: Blob, url: string) => void; facing?: "environment" | "user" }) {
  const video = useRef<HTMLVideoElement>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let stream: MediaStream | null = null;
    openCamera(video.current!, facing).then((s) => (stream = s)).catch(() => setErr("Camera blocked. Allow camera access."));
    return () => stopStream(stream);
  }, [facing]);
  return (
    <div className="camera">
      {err ? <p className="error">{err}</p> : <video ref={video} muted playsInline />}
      <button className="big" disabled={!!err} onClick={async () => {
        const b = await snapshot(video.current!);
        onCapture(b, URL.createObjectURL(b));
      }}>📷 Take photo</button>
      <p className="muted">One clear photo of the face, good light, no sunglasses.</p>
    </div>
  );
}
