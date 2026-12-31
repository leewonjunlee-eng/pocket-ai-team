import {add, button, date, toast} from './ui.js';

function markdown(node, text, images) {
  node.innerHTML = DOMPurify.sanitize(marked.parse(text, {breaks: true}), {
    USE_PROFILES: {html: true}, FORBID_TAGS: ['style', 'form', 'input', 'button', ...(images ? [] : ['img'])],
    FORBID_ATTR: ['style', 'id', 'class', 'name']
  });
  for (const code of node.querySelectorAll('pre > code')) {
    const copy = add(code.parentNode, 'button', '', 'Copy');
    code.before(copy);
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(code.textContent); copy.textContent = 'Copied'; }
      catch { toast('Copy failed'); }
      setTimeout(() => { copy.textContent = 'Copy'; }, 1600);
    };
  }
}


const parts = content => Array.isArray(content) ? content : [{type:'text',text:content || ''}];
const imageURL = part => /^(data:image\/(png|jpeg|gif|webp);base64,[a-z0-9+/=]+|\/api\/claude\/photos\/[0-9a-f]{32}\.[a-z]+)$/i.test(part.image_url?.url) ? part.image_url.url : '';
function source(content) {
  return parts(content).map(p => p.type === 'text' ? p.text :
    imageURL(p) ? '![](' + imageURL(p) + ')' : '').join('\n');
}

export function renderMessage(parent, {role,content,timestamp,tool_name}, images = true) {
  if (role === 'tool') {
    const chip = add(parent,'details','tool');
    add(chip,'summary','chip',tool_name || 'Tool');
    add(chip,'div','',source(content));
    return;
  }
  const row = add(parent,'article',role + '-row');
  const body = add(row,'div',role === 'user' ? 'user' : '');
  const actions = add(row,'div','actions');
  if (timestamp) add(actions,'time','',date(timestamp));
  button(actions,'Copy',async () => {
    await navigator.clipboard.writeText(source(content));
    toast('복사했습니다.');
  });
  function update(value) {
    content = value;
    body.replaceChildren();
    for (const part of parts(value)) {
      if (part.type === 'text') {
        if (role === 'assistant') markdown(add(body,'div','markdown'),part.text || '',images);
        else body.append(part.text);
      } else if (imageURL(part)) {
        const img = add(body,'img');
        img.alt = '첨부 이미지';
        img.src = imageURL(part);
      }
    }
  }
  update(content);
  return update;
}

export const visible = m => m.role === 'tool' ||
  (['assistant','user'].includes(m.role) && !!source(m.content).trim());

export function download(title, messages) {
  const md = ['# ' + title,...messages.filter(visible).map(m =>
    '## ' + (m.tool_name || m.role) + '\n\n' + source(m.content))].join('\n\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([md],{type:'text/markdown'}));
  link.download = title + '.md';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href),1000);
}
