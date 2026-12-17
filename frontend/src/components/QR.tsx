import QRCode from "qrcode";
import { useEffect, useState } from "react";

export function QR({ text, size = 180, label }: { text: string; size?: number; label?: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    QRCode.toDataURL(text, { margin: 1, width: size, errorCorrectionLevel: "M" }).then(setSrc);
  }, [text, size]);
  return (
    <figure className="qr">
      {src && <img src={src} width={size} height={size} alt={label ?? "QR code"} />}
      {label && <figcaption>{label}</figcaption>}
    </figure>
  );
}
