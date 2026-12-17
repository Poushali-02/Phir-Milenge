/** Camera and microphone helpers. Everything needs HTTPS (Amplify) or localhost. */

export async function openCamera(video: HTMLVideoElement, facing: "environment" | "user" = "environment"): Promise<MediaStream> {
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: facing }, width: { ideal: 1280 }, height: { ideal: 720 } },
    audio: false,
  });
  video.srcObject = stream;
  video.setAttribute("playsinline", "true");
  await video.play();
  return stream;
}

export function stopStream(stream: MediaStream | null | undefined): void {
  stream?.getTracks().forEach((t) => t.stop());
}

export function snapshot(video: HTMLVideoElement, maxSide = 1024): Promise<Blob> {
  const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(video.videoWidth * scale);
  c.height = Math.round(video.videoHeight * scale);
  c.getContext("2d")!.drawImage(video, 0, 0, c.width, c.height);
  return new Promise((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error("no image"))), "image/jpeg", 0.85));
}

export type Recording = { blob: Blob; url: string; seconds: number };

/** Record from the mic for up to maxSeconds; call the returned stop() to end early. */
export async function startRecording(maxSeconds: number, onDone: (r: Recording) => void, onTick?: (s: number) => void) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  const type = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "audio/webm";
  const rec = new MediaRecorder(stream, { mimeType: type });
  const chunks: Blob[] = [];
  const started = Date.now();
  rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  rec.onstop = () => {
    stopStream(stream);
    clearInterval(tick);
    const blob = new Blob(chunks, { type: "audio/webm" });
    onDone({ blob, url: URL.createObjectURL(blob), seconds: Math.round((Date.now() - started) / 1000) });
  };
  rec.start(250);
  const tick = window.setInterval(() => {
    const s = Math.floor((Date.now() - started) / 1000);
    onTick?.(s);
    if (s >= maxSeconds && rec.state === "recording") rec.stop();
  }, 250);
  return { stop: () => rec.state === "recording" && rec.stop() };
}
