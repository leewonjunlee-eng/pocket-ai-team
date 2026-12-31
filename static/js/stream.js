import {events, request, runPath} from './api.js';
import {add, $, toast} from './ui.js';
import {renderMessage} from './messages.js';
import {payload, photoURL} from './composer.js';
const scrollBox = $('#scroll');

function approval(parent, data, signal, turn) {
  const run = turn.path || runPath(data.run_id);
  const card = add(parent, 'div', 'approval');
  add(card, 'strong', '', 'Approval required');
  if (data.description) add(card, 'p', '', data.description);
  if (data.command) add(card, 'div', 'command', data.command);
  const buttons = add(card, 'div'), error = add(card, 'div', 'error');
  const labels = {once: 'Allow once', session: 'Allow for session', always: 'Always allow', deny: 'Deny'};
  for (const item of data.choices) {
    const choice = item.value ?? item.id ?? item.choice ?? item;
    const button = add(buttons, 'button', '', item.label || labels[choice] || choice);
    let sure = !item.confirm;
    button.onclick = async () => {
      if (!sure) { // a choice that covers more than this request is confirmed once
        sure = true;
        error.textContent = item.confirm;
        button.textContent = '확인 · ' + item.label;
        return;
      }
      error.textContent = '';
      for (const b of buttons.children) b.disabled = true;
      try {
        await request(run + '/approval', 'POST',
          {choice, request_id: data.request_id});
        buttons.textContent = item.label || button.textContent;
        turn.onChoice?.(choice);
      } catch (err) {
        toast(err.message); error.textContent = err.message;
        if (!signal.aborted) for (const b of buttons.children) b.disabled = false;
      }
    };
  }
  signal.addEventListener('abort', () => {
    for (const b of buttons.children) b.disabled = true;
  }, {once: true});
}

export async function stream(body, answer, turn) {
  const {signal} = turn.controller;
  let bubble, text = '', thinking;
  const tools = new Map();
  const status = add(answer, 'div', 'note', 'Working…');
  signal.addEventListener('abort', () => status.remove(), {once: true});
  for await (const [event, d] of events(body)) {
    if (signal.aborted) return;
    if (d.run_id && !turn.id) {
      turn.id = d.run_id;
      turn.update();
    }
    const follow = scrollBox.scrollHeight - scrollBox.scrollTop - scrollBox.clientHeight < 90;
    if (!['run.queued','run.started','message.started','queue'].includes(event)) status.remove();
    switch (event) {
      case 'run.queued': status.textContent = 'Queued…'; break;
      case 'run.started':
        status.textContent = 'Working…';
        { const model = d.runtime?.model || d.runtime?.requested?.model; // Hermes fills `model` only at completion
          if (model) add(answer, 'div', 'note', model); }
        break;
      case 'message.started':
        bubble = null; text = ''; thinking = null;
        break;
      case 'assistant.delta':
      case 'assistant.completed':
        text = event === 'assistant.delta' ? text + d.delta : d.content;
        bubble ??= renderMessage(answer, {role:'assistant', timestamp:Date.now()});
        bubble(text || '');
        thinking = null;
        break;
      case 'assistant.commentary':
        if (!d.already_streamed) add(answer, 'div', 'note', d.text);
        break;
      case 'tool.progress':
        if (d.tool_name === '_thinking') {
          if (!thinking) {
            const details = add(answer, 'details');
            add(details, 'summary', '', 'Thinking…');
            thinking = add(details, 'div');
          }
          thinking.append(d.delta);
        } else add(answer, 'div', 'note', d.delta);
        break;
      case 'tool.started':
      case 'tool.completed':
      case 'tool.failed': {
        const key = d.tool_call_id || d.tool_name;
        const chip = tools.get(key) || add(answer, 'div', 'chip');
        const state = event.split('.')[1];
        if (state === 'started') tools.set(key, chip);
        else tools.delete(key);
        chip.title = d.preview || chip.title;
        chip.textContent = d.tool_name + ' · ' + (state === 'started' ? 'running' : state) +
          (chip.title ? ' — ' + chip.title : '');
        chip.classList.toggle('error', state === 'failed');
        break;
      }
      case 'user.message': // one that waited in the queue: its answer starts here
        add(answer,'div','turn-gap');
        renderMessage(answer, {role:'user', content:payload(d.text,(d.photos || []).map(photoURL)), timestamp:Date.now()});
        bubble = null; text = ''; thinking = null;
        break;
      case 'queue': turn.onQueue?.(d.items); break;
      case 'approval.request': approval(answer, d, signal, turn); break;
      case 'error': toast(d.message); add(answer, 'div', 'error', d.message); return true;
      case 'run.failed': {
        const message = d.error?.message || d.error || 'Run failed';
        add(answer, 'div', 'error', message);
        toast(message);
        break;
      }
      case 'run.cancelled': add(answer, 'div', 'note', 'Cancelled'); break;
      case 'run.completed':
      case 'done': return true;
    }
    if (follow) scrollBox.scrollTop = scrollBox.scrollHeight;
    if (event === 'run.failed' || event === 'run.cancelled') return true;
  }
}

