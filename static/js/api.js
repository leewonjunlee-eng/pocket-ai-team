export const sessionsPath = '/api/sessions';
export const path = id => sessionsPath + '/' + encodeURIComponent(id);
export const runPath = id => '/api/runs/' + encodeURIComponent(id);
export const api = async (...args) => {
  const response = await request(...args);
  if (response.status !== 204) return response.json();
};

export const models = () => request('/api/models', 'GET', undefined, undefined, 'no-store').then(r => r.json());

export async function request(url, method = 'GET', body, signal, cache) {
  const headers = {};
  if (method !== 'GET') headers['X-Requested-With'] = 'hermes-web';
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(url, { method, headers, body: JSON.stringify(body), signal, cache });
  if (res.status === 401) document.dispatchEvent(new Event('unauthorized'));
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    const fallback = {401: 'Incorrect password.', 429: 'Too many attempts. Please try again later.'};
    throw Object.assign(new Error(data?.error?.message || (typeof data?.error === 'string' && data.error) || fallback[res.status] || 'Request failed (' + res.status + ')'),{status:res.status});
  }
  return res;
}

export async function* events(body) {
  const reader = body.getReader(), decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value, {stream: !done});
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = done ? '' : frames.pop();
      for (const frame of frames) {
        let event = '';
        const data = [];
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          if (line.startsWith('data:')) data.push(line.slice(5).trimStart());
        }
        if (event) yield [event, event === 'done' && !data.join('').startsWith('{') ? {} : JSON.parse(data.join('\n') || '{}')];
      }
      if (done) return;
    }
  } finally { await reader.cancel().catch(() => {}); }
}

