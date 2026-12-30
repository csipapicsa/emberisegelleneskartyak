// Shared by the /admin/ pages; server/admin_pages.py puts it into each page.
// Text goes in through textContent / value, never as HTML.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function request(url, options) {
  let res;
  try {
    res = await fetch(url, options);
  } catch {
    throw new Error('Nincs kapcsolat');
  }
  if (res.status === 204) return null;
  if (res.ok) return res.json();
  const body = await res.json().catch(() => ({}));
  throw new Error(typeof body.detail === 'string' ? body.detail : `Hiba (${res.status})`);
}

function fitHeight(textarea) {
  textarea.style.height = 'auto';
  textarea.style.height = `${textarea.offsetHeight - textarea.clientHeight + textarea.scrollHeight}px`;
}

// Both sites look the same, so staging says which one it is.
const onStaging = location.hostname.startsWith('staging.');
if (onStaging) document.body.prepend(el('p', {className: 'staging', textContent: 'TESZT OLDAL'}));
