// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

// The preview registers Browser job only if tabCall exists before main.mjs.
(() => {
  const token = location.hash.slice(1);
  if (!token || window !== window.top) return;
  history.replaceState(null, '', location.pathname + location.search);
  const socket = new WebSocket('ws://' + location.host + '/_desktop');
  const pending = [];
  const ended = new Error('Desktop session ended');
  socket.onopen = () => socket.send(token);
  socket.onmessage = ({ data }) => {
    const { resolve, reject } = pending.shift();
    const reply = JSON.parse(data);
    if (reply.error) reject(new Error(reply.error));
    else resolve(reply);
  };
  socket.onclose = () => {
    for (const { reject } of pending.splice(0)) reject(ended);
  };
  window.addEventListener('pagehide', () => socket.close());
  globalThis.tabCall = (method, arg) => new Promise((resolve, reject) => {
    if (socket.readyState >= WebSocket.CLOSING) return reject(ended);
    const data = JSON.stringify([method, arg]);
    pending.push({ resolve, reject });
    if (socket.readyState === WebSocket.CONNECTING) {
      socket.addEventListener('open', () => socket.send(data), { once: true });
    } else {
      socket.send(data);
    }
  });
})();
