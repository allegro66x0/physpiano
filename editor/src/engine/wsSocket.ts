// 本物のエンジンへの WebSocket(ws://127.0.0.1:<port>/ws?token=<token>)

import type { EditorToEngine, EngineSocket, EngineToEditor } from "./messages";

export function engineUrl(port: string, token: string | null, host = "127.0.0.1"): string {
  const q = token ? `?token=${encodeURIComponent(token)}` : "";
  return `ws://${host}:${port}/ws${q}`;
}

export class WsSocket implements EngineSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: EngineToEditor) => void) | null = null;
  onclose: (() => void) | null = null;
  private ws: WebSocket;
  private closed = false;

  constructor(url: string) {
    this.ws = new WebSocket(url);
    this.ws.onopen = () => this.onopen?.();
    this.ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") return;
      let msg: EngineToEditor;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        console.warn("エンジンから JSON でないメッセージ", ev.data);
        return;
      }
      if (msg && typeof msg === "object" && typeof msg.type === "string") this.onmessage?.(msg);
    };
    this.ws.onclose = () => {
      if (this.closed) return;
      this.closed = true;
      this.onclose?.();
    };
    this.ws.onerror = () => {
      // onclose が続いて呼ばれるので、ここでは何もしない
    };
  }

  send(msg: EditorToEngine): void {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  close(): void {
    this.closed = true;
    this.ws.close();
  }
}
