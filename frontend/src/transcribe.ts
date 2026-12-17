import {
  StartStreamTranscriptionCommand,
  TranscribeStreamingClient,
  type AudioStream,
  type LanguageCode,
} from "@aws-sdk/client-transcribe-streaming";
import { fromCognitoIdentityPool } from "@aws-sdk/credential-provider-cognito-identity";
import { currentUser } from "./auth";
import { config } from "./config";

const SAMPLE_RATE = 16000;

// AudioWorklet that hands raw Float32 frames to the page.
const WORKLET = `
class PcmTap extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage(ch.slice(0));
    return true;
  }
}
registerProcessor("pcm-tap", PcmTap);
`;

function toPcm16(f: Float32Array): Uint8Array {
  const out = new DataView(new ArrayBuffer(f.length * 2));
  for (let i = 0; i < f.length; i++) {
    const s = Math.max(-1, Math.min(1, f[i]));
    out.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true); // signed 16-bit little-endian
  }
  return new Uint8Array(out.buffer);
}

export type Segment = { text: string; partial: boolean };

/**
 * Stream the microphone to Amazon Transcribe Streaming. Credentials are short-lived,
 * from the Cognito Identity Pool, and only allow starting a transcription stream.
 */
export async function startListening(language: LanguageCode, onSegment: (s: Segment) => void, onError: (e: Error) => void) {
  const user = await currentUser();
  if (!user) throw new Error("Please sign in again");

  const mic = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true },
  });
  const ctx = new AudioContext({ sampleRate: SAMPLE_RATE }); // browser resamples to 16 kHz
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" })));
  const node = new AudioWorkletNode(ctx, "pcm-tap");
  ctx.createMediaStreamSource(mic).connect(node);

  const queue: Float32Array[] = [];
  let wake: (() => void) | null = null;
  let stopped = false;
  node.port.onmessage = (e) => {
    queue.push(e.data as Float32Array);
    wake?.();
  };

  async function* audio(): AsyncGenerator<AudioStream> {
    const want = SAMPLE_RATE / 10; // ~100 ms chunks
    let buf: Float32Array[] = [];
    let n = 0;
    while (!stopped) {
      if (!queue.length) await new Promise<void>((r) => (wake = r));
      wake = null;
      while (queue.length) {
        const f = queue.shift()!;
        buf.push(f);
        n += f.length;
      }
      if (n >= want) {
        const all = new Float32Array(n);
        let o = 0;
        for (const f of buf) { all.set(f, o); o += f.length; }
        buf = [];
        n = 0;
        yield { AudioEvent: { AudioChunk: toPcm16(all) } };
      }
    }
  }

  const client = new TranscribeStreamingClient({
    region: config.region,
    credentials: fromCognitoIdentityPool({
      clientConfig: { region: config.region },
      identityPoolId: config.identityPoolId,
      logins: { [`cognito-idp.${config.region}.amazonaws.com/${config.userPoolId}`]: user.idToken },
    }),
  });

  const run = (async () => {
    try {
      const res = await client.send(new StartStreamTranscriptionCommand({
        LanguageCode: language,
        MediaEncoding: "pcm",
        MediaSampleRateHertz: SAMPLE_RATE,
        ...(config.transcribeVocabulary && language === "hi-IN" ? { VocabularyName: config.transcribeVocabulary } : {}),
        AudioStream: audio(),
      }));
      for await (const ev of res.TranscriptResultStream ?? []) {
        for (const r of ev.TranscriptEvent?.Transcript?.Results ?? []) {
          const text = r.Alternatives?.[0]?.Transcript;
          if (text) onSegment({ text, partial: !!r.IsPartial });
        }
      }
    } catch (e) {
      if (!stopped) onError(e as Error);
    }
  })();

  return {
    stop: async () => {
      stopped = true;
      wake?.();
      mic.getTracks().forEach((t) => t.stop());
      await ctx.close();
      await run;
    },
  };
}
