import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { TableKit } from '@tiptap/extension-table';
import Image from '@tiptap/extension-image';

(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  if (!$('#tab-pages')) return;
  const form = $('#page-form');
  const emptyDocument = () => ({ type: 'doc', content: [{ type: 'paragraph' }] });
  let current = null, baseline = '', busy = false, loading = false, signedIn = false;
  let offset = 0, total = 0, limit = 20, listVersion = 0, epoch = 0, slugEdited = false;
  let imageSource = '', imagePosition = null, imageAttributes = {};
  const toolbarButtons = [];
  const imageDimension = value => {
    if (value == null || value === '') return null;
    if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+$/.test(value))) return null;
    const number = Number(value);
    return Number.isInteger(number) && number >= 1 && number <= 10000 ? number : null;
  };
  const validLink = value => {
    if (!value || /[\u0000-\u0020\u007f\\]/.test(value)) return false;
    if (value.startsWith('/')) return !value.startsWith('//');
    try { return ['https:', 'http:', 'mailto:'].includes(new URL(value).protocol); } catch { return false; }
  };
  const LocalImage = Image.extend({
    addAttributes() {
      return {
        ...this.parent(),
        width: { default: null, parseHTML: element => imageDimension(element.getAttribute('width')) },
        height: { default: null, parseHTML: element => imageDimension(element.getAttribute('height')) },
        align: {
          default: 'none',
          parseHTML: element => element.getAttribute('data-align') === 'left' ? 'left' : 'none',
          renderHTML: attributes => attributes.align === 'left' ? { 'data-align': 'left' } : {},
        },
      };
    },
    parseHTML() { return [{ tag: 'img[src]', getAttrs: node => String(node.getAttribute('src') || '').startsWith('/page-media/') ? null : false }]; },
  });
  const editor = new Editor({
    element: $('#page-rich-editor'), injectCSS: false,
    extensions: [
      StarterKit.configure({ heading: { levels: [2, 3] }, link: { openOnClick: false, autolink: false, defaultProtocol: 'https', isAllowedUri: validLink, HTMLAttributes: { rel: 'noopener noreferrer' } } }),
      TableKit.configure({ table: { resizable: false } }),
      LocalImage.configure({ allowBase64: false }),
    ],
    content: emptyDocument(),
    editorProps: { attributes: { role: 'textbox', 'aria-multiline': 'true', 'aria-label': 'Page content', spellcheck: 'true' } },
    onUpdate: () => { if (!loading) sync(); },
    onSelectionUpdate: () => syncToolbar(),
  });
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const fmtDate = value => {
    if (!value) return '';
    const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z');
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  };
  function message(selector, text) { const n = $(selector); n.textContent = text || ''; n.hidden = !text; }
  function documentJSON() {
    const document = editor.getJSON();
    function normalize(n) {
      // Tiptap 3 serializes an optional ordered-list numbering style. The public
      // document contract supports decimal lists only, so omit this editor default.
      if (n.type === 'orderedList' && n.attrs) delete n.attrs.type;
      if (['tableCell', 'tableHeader'].includes(n.type) && n.attrs) delete n.attrs.align;
      if (n.type === 'image' && n.attrs) {
        for (const key of ['width', 'height']) {
          const value = imageDimension(n.attrs[key]);
          if (value == null) delete n.attrs[key]; else n.attrs[key] = value;
        }
        if (n.attrs.align === 'none' || n.attrs.align == null) delete n.attrs.align;
      }
      for (const mark of n.marks || []) if (mark.type === 'link') {
        const { href, target } = mark.attrs;
        mark.attrs = { href, ...(target === '_blank' ? { target } : {}) };
      }
      for (const child of n.content || []) normalize(child);
    }
    normalize(document); return document;
  }
  function draft() {
    return { title: form.elements.title.value.trim(), slug: form.elements.slug.value.trim(), description: form.elements.description.value.trim(),
      nav_label: form.elements.nav_label.value.trim(), nav_order: Number(form.elements.nav_order.value), show_in_footer: form.elements.show_in_footer.checked, document: documentJSON() };
  }
  const fingerprint = () => JSON.stringify(draft());
  const dirty = () => !$('#page-editor-view').hidden && baseline !== fingerprint();
  const trashed = () => current?.status === 'trash';
  function syncToolbar() {
    for (const { button, active, can } of toolbarButtons) {
      if (active) button.setAttribute('aria-pressed', String(active()));
      button.disabled = busy || trashed() || (can ? !can() : false);
    }
    const options = $('#page-table-action');
    if (options) options.disabled = busy || trashed() || !editor.isActive('table');
  }
  function sync() {
    const changed = dirty();
    const state = $('#page-save-state');
    state.textContent = busy ? 'Working…' : changed ? 'Unsaved changes' : trashed() ? 'In trash' : current?.has_unpublished_changes && current?.published ? 'Draft differs from published page' : current?.published ? 'Published · draft saved' : current ? 'Draft saved' : 'New draft';
    state.classList.toggle('is-dirty', changed);
    $('#page-word-count').textContent = `${editor.getText().trim().split(/\s+/).filter(Boolean).length.toLocaleString()} words`;
    $('#page-url-preview').textContent = '/' + form.elements.slug.value + '/';
    $('#page-save').disabled = busy || trashed() || (!!current && !changed);
    $('#page-publish').disabled = busy || trashed();
    $('#page-publish').textContent = current?.published ? 'Publish changes' : 'Publish';
    $('#page-preview').disabled = busy;
    $('#page-back').disabled = busy;
    for (const id of ['page-unpublish', 'page-trash', 'page-restore', 'page-history-refresh', 'page-reload']) $('#' + id).disabled = busy;
    form.inert = busy;
    for (const field of form.querySelectorAll('input,textarea')) field.disabled = trashed();
    editor.setEditable(!busy && !trashed(), false);
    syncToolbar();
  }
  function resetFeedback() { message('#page-error', ''); message('#page-feedback', ''); $('#page-reload').hidden = true; }
  async function api(path, method = 'GET', body) {
    const generation = epoch;
    const result = await window.neuroAdmin.api('pages' + path, method, body);
    if (generation !== epoch || !signedIn) throw new Error('Your session ended. Sign in again.');
    return result;
  }
  async function run(task) {
    if (busy) return;
    busy = true; resetFeedback(); sync();
    try { await task(); }
    catch (error) {
      const conflict = error.status === 409;
      message($('#page-editor-view').hidden ? '#pages-list-error' : '#page-error', conflict ? `${error.message} Your changes are still in the editor. Copy any text you need before reloading the saved version.` : error.message);
      $('#page-reload').hidden = !(conflict && current);
      if (!$('#page-editor-view').hidden) $('#page-error').scrollIntoView({ block: 'nearest' });
    } finally { busy = false; sync(); }
  }
  function showPage(data) {
    loading = true; current = data;
    const value = data?.draft || { title: '', slug: '', description: '', nav_label: '', nav_order: 0, show_in_footer: false, document: emptyDocument() };
    for (const key of ['title', 'slug', 'description', 'nav_label', 'nav_order']) form.elements[key].value = value[key] ?? '';
    form.elements.show_in_footer.checked = !!value.show_in_footer;
    editor.commands.setContent(value.document || emptyDocument(), { emitUpdate: false });
    slugEdited = !!data;
    $('#pages-list-view').hidden = true; $('#page-editor-view').hidden = false;
    $('#page-editor-heading').textContent = data ? 'Edit page' : 'New page';
    $('#page-publication-tools').hidden = !data;
    $('#page-unpublish').hidden = !data?.published || trashed();
    $('#page-trash').hidden = !data || trashed();
    $('#page-restore').hidden = !trashed();
    $('#page-history-section').hidden = !data;
    $('#page-publication-note').textContent = trashed() ? 'This page is in the trash and is not available on the site.' : data?.published ? `Published ${fmtDate(data.published_at)}. Saving a draft leaves the published page unchanged.` : 'This page has not been published.';
    const live = $('#page-live-link'); live.hidden = !data?.published || trashed();
    if (data?.published?.slug) live.href = '/' + encodeURIComponent(data.published.slug) + '/'; else live.removeAttribute('href');
    baseline = fingerprint(); loading = false; resetFeedback(); sync();
    $('#page-history').replaceChildren();
    if (data) loadHistory(data.id);
  }
  function canLeave() {
    if (busy) { message('#page-error', 'Wait for the current request to finish.'); return false; }
    if (!dirty()) return true;
    if (!window.confirm('Discard unsaved page changes?')) return false;
    showPage(current); return true;
  }
  window.neuroPages = { canLeave };
  window.addEventListener('beforeunload', event => { if (dirty() || busy) { event.preventDefault(); event.returnValue = ''; } });
  async function loadList() {
    if (!signedIn || !window.neuroAdmin) return;
    const version = ++listVersion;
    const params = new URLSearchParams(new FormData($('#pages-search'))); params.set('offset', offset);
    message('#pages-list-error', ''); $('#pages-list-message').textContent = 'Loading pages…';
    $('#pages-prev').disabled = $('#pages-next').disabled = true;
    try {
      const data = await api('?' + params);
      if (version !== listVersion) return;
      total = data.total; limit = data.limit; offset = data.offset;
      const container = $('#pages-list'); container.replaceChildren();
      for (const page of data.results) {
        const value = page.draft || page;
        const row = node('article', null, 'page-list-row');
        const name = node('div'); name.append(node('h2', value.title || 'Untitled page'), node('p', '/' + (value.slug || '') + '/'));
        const status = page.status === 'trash' ? 'In trash' : page.status === 'published' ? (page.has_unpublished_changes ? 'Unpublished changes' : 'Published') : 'Draft';
        const badge = node('span', status, 'page-status' + (page.has_unpublished_changes && page.published ? ' has-changes' : ''));
        const time = node('time', fmtDate(page.updated_at)); if (page.updated_at) time.dateTime = page.updated_at;
        const edit = node('button', page.status === 'trash' ? 'View' : 'Edit', 'secondary'); edit.type = 'button'; edit.setAttribute('aria-label', `${edit.textContent} ${value.title}`);
        edit.addEventListener('click', () => run(async () => { showPage(await api('/' + page.id)); form.elements.title.focus(); }));
        row.append(name, badge, time, edit); container.append(row);
      }
      if (!data.results.length) {
        const empty = node('div', null, 'empty-state');
        empty.append(node('h2', 'No pages found'), node('p', 'Choose another status or search term, or create a page.')); container.append(empty);
      }
      $('#pages-list-message').textContent = `${total.toLocaleString()} ${total === 1 ? 'page' : 'pages'}`;
      $('#pages-range').textContent = total ? `${offset + 1}–${Math.min(offset + limit, total)} of ${total}` : '';
      $('#pages-prev').disabled = !offset; $('#pages-next').disabled = offset + limit >= total;
    } catch (error) { if (version === listVersion) { message('#pages-list-error', error.message); $('#pages-list-message').textContent = ''; } }
  }
  async function loadHistory(id, historyOffset = 0) {
    message('#page-history-error', '');
    try {
      const data = await api('/' + id + '/history?offset=' + historyOffset);
      if (current?.id !== id) return;
      const container = $('#page-history');
      if (!historyOffset) container.replaceChildren();
      container.querySelector('.page-history-more')?.remove();
      for (const revision of data.results) {
        const item = node('div', null, 'page-history-item');
        item.append(node('strong', revision.title || 'Untitled page'), node('p', `${revision.action.replaceAll('_', ' ')} · ${fmtDate(revision.created_at)}`));
        if (!trashed()) {
          const restore = node('button', 'Restore as draft', 'secondary'); restore.type = 'button';
          restore.addEventListener('click', () => {
            if (!canLeave() || !window.confirm('Restore this version as the draft? The published page will stay unchanged.')) return;
            run(async () => { showPage(await api(`/${id}/history/${revision.id}/restore`, 'POST', { revision: current.revision })); message('#page-feedback', 'Version restored as a draft.'); });
          }); item.append(restore);
        }
        container.append(item);
      }
      if (!data.results.length) container.append(node('p', 'No saved versions.', 'small muted'));
      if ((data.offset || 0) + data.results.length < (data.total || 0)) {
        const more = node('button', 'Load older versions', 'secondary page-history-more'); more.type = 'button';
        more.addEventListener('click', async () => { more.disabled = true; await loadHistory(id, (data.offset || 0) + data.results.length); more.disabled = false; });
        container.append(more);
      }
    } catch (error) { if (current?.id === id) message('#page-history-error', error.message); }
  }
  function validate() {
    if (!form.reportValidity()) return false;
    if (new TextEncoder().encode(JSON.stringify(editor.getJSON())).length > 100 * 1024) { message('#page-error', 'The document is too large. Reduce the text or table content before saving.'); return false; }
    return true;
  }
  async function saveDraft() {
    const data = current ? await api('/' + current.id, 'PUT', { revision: current.revision, ...draft() }) : await api('', 'POST', draft());
    showPage(data); return data;
  }
  $('#page-save').addEventListener('click', () => { if (validate()) run(async () => { await saveDraft(); message('#page-feedback', 'Draft saved.'); }); });
  $('#page-publish').addEventListener('click', () => {
    if (!validate()) return;
    run(async () => {
      if (!current || dirty()) await saveDraft();
      showPage(await api('/' + current.id + '/publish', 'POST', { revision: current.revision })); message('#page-feedback', 'Page published.');
    });
  });
  $('#page-preview').addEventListener('click', () => {
    if (!validate()) return;
    run(async () => {
      const data = await api('/preview', 'POST', draft());
      // Only this authenticated server endpoint supplies preview markup. It validates
      // the document and renders the HTML through the server's allowlist renderer.
      $('#page-preview-content').innerHTML = data.html;
      $('#page-preview-content').querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
      $('#page-preview-dialog').showModal();
    });
  });
  const actions = { unpublish: 'Unpublish this page? Its public URL will stop serving the page.', trash: 'Move this page to the trash? You can restore it later.', restore: 'Restore this page from the trash? It will be a draft until you publish it.' };
  for (const [action, question] of Object.entries(actions)) $('#' + 'page-' + action).addEventListener('click', () => {
    if (!current || !canLeave() || !window.confirm(question)) return;
    run(async () => { showPage(await api('/' + current.id + '/' + action, 'POST', { revision: current.revision })); message('#page-feedback', { unpublish: 'Page unpublished.', trash: 'Page moved to trash.', restore: 'Page restored as a draft.' }[action]); });
  });
  $('#page-reload').addEventListener('click', () => { if (current && canLeave()) run(async () => showPage(await api('/' + current.id))); });
  $('#page-back').addEventListener('click', () => { if (!canLeave()) return; $('#page-editor-view').hidden = true; $('#pages-list-view').hidden = false; loadList(); $('#page-new').focus(); });
  $('#page-new').addEventListener('click', () => { if (canLeave()) { showPage(null); form.elements.title.focus(); } });
  $('#pages-search').addEventListener('submit', event => { event.preventDefault(); offset = 0; loadList(); });
  $('#pages-status-filter').addEventListener('change', () => { offset = 0; loadList(); });
  $('#pages-prev').addEventListener('click', () => { offset = Math.max(0, offset - limit); loadList(); });
  $('#pages-next').addEventListener('click', () => { offset += limit; loadList(); });
  $('#page-history-refresh').addEventListener('click', () => { if (current) loadHistory(current.id); });
  form.addEventListener('submit', event => { event.preventDefault(); $('#page-save').click(); });
  form.addEventListener('input', sync);
  form.elements.slug.addEventListener('input', () => { slugEdited = true; });
  form.elements.title.addEventListener('input', () => {
    if (!slugEdited && !current) { form.elements.slug.value = form.elements.title.value.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0,80); sync(); }
  });
  form.addEventListener('keydown', event => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') { event.preventDefault(); $('#page-save').click(); } });
  document.querySelectorAll('[data-page-close]').forEach(button => button.addEventListener('click', () => $('#' + button.dataset.pageClose).close()));

  function toolbarGroup(label) { const group = node('div', null, 'page-toolbar-group'); group.setAttribute('role', 'group'); group.setAttribute('aria-label', label); $('#page-toolbar').append(group); return group; }
  function command(group, label, text, action, active, can) {
    const button = node('button', text); button.type = 'button'; button.title = label; button.setAttribute('aria-label', label);
    if (active) button.setAttribute('aria-pressed', 'false');
    button.addEventListener('mousedown', event => event.preventDefault());
    button.addEventListener('click', () => { if (!busy && !trashed()) { action(); syncToolbar(); } });
    group.append(button); toolbarButtons.push({ button, active, can }); return button;
  }
  let group = toolbarGroup('Paragraph styles');
  command(group, 'Paragraph', 'P', () => editor.chain().focus().setParagraph().run(), () => editor.isActive('paragraph'));
  for (const level of [2,3]) command(group, `Heading ${level}`, `H${level}`, () => editor.chain().focus().toggleHeading({ level }).run(), () => editor.isActive('heading', { level }));
  group = toolbarGroup('Text styles');
  for (const [name,label,text] of [['bold','Bold','B'],['italic','Italic','I'],['underline','Underline','U'],['strike','Strikethrough','S'],['code','Inline code','Code']]) {
    const button = command(group, label, text, () => editor.chain().focus()['toggle'+name[0].toUpperCase()+name.slice(1)]().run(), () => editor.isActive(name));
    if (name === 'bold') button.style.fontWeight = '800';
    if (name === 'italic') button.style.fontStyle = 'italic';
    if (name === 'underline') button.style.textDecoration = 'underline';
    if (name === 'strike') button.style.textDecoration = 'line-through';
  }
  group = toolbarGroup('Lists and blocks');
  command(group, 'Bulleted list', '• List', () => editor.chain().focus().toggleBulletList().run(), () => editor.isActive('bulletList'));
  command(group, 'Numbered list', '1. List', () => editor.chain().focus().toggleOrderedList().run(), () => editor.isActive('orderedList'));
  command(group, 'Block quote', 'Quote', () => editor.chain().focus().toggleBlockquote().run(), () => editor.isActive('blockquote'));
  command(group, 'Code block', 'Pre', () => editor.chain().focus().toggleCodeBlock().run(), () => editor.isActive('codeBlock'));
  command(group, 'Horizontal divider', 'Divider', () => editor.chain().focus().setHorizontalRule().run());
  group = toolbarGroup('Links and media');
  command(group, 'Insert or edit link', 'Link', () => {
    $('#page-link-url').value = editor.getAttributes('link').href || ''; message('#page-link-error', '');
    $('#page-link-remove').hidden = !editor.isActive('link'); $('#page-link-dialog').showModal(); $('#page-link-url').focus();
  }, () => editor.isActive('link'));
  command(group, 'Insert or edit image', 'Image', () => {
    const active = editor.isActive('image'); imageAttributes = active ? editor.getAttributes('image') : {}; imageSource = imageAttributes.src || ''; imagePosition = editor.state.selection.from;
    $('#page-image-file').value = ''; $('#page-image-file').required = !imageSource; $('#page-image-alt').value = imageAttributes.alt || '';
    $('#page-image-width').value = imageDimension(imageAttributes.width) ?? '';
    $('#page-image-align').value = imageAttributes.align === 'left' ? 'left' : 'none';
    $('#page-image-submit').textContent = active ? 'Update image' : 'Insert image'; message('#page-image-error', ''); $('#page-image-dialog').showModal();
  });
  group = toolbarGroup('Tables');
  command(group, 'Insert table with header row', 'Table', () => editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run());
  const tableMenu = node('select'); tableMenu.id = 'page-table-action'; tableMenu.setAttribute('aria-label', 'Table actions'); tableMenu.append(new Option('Table actions', ''));
  for (const [value,label] of [['addRowBefore','Row above'],['addRowAfter','Row below'],['deleteRow','Delete row'],['addColumnBefore','Column before'],['addColumnAfter','Column after'],['deleteColumn','Delete column'],['toggleHeaderRow','Toggle header row'],['toggleHeaderColumn','Toggle header column'],['mergeCells','Merge cells'],['splitCell','Split cell'],['deleteTable','Delete table']]) tableMenu.append(new Option(label,value));
  tableMenu.addEventListener('change', () => { if (tableMenu.value) editor.chain().focus()[tableMenu.value]().run(); tableMenu.value = ''; sync(); }); group.append(tableMenu);
  group = toolbarGroup('History');
  command(group, 'Undo', 'Undo', () => editor.chain().focus().undo().run(), null, () => editor.can().undo());
  command(group, 'Redo', 'Redo', () => editor.chain().focus().redo().run(), null, () => editor.can().redo());

  $('#page-link-form').addEventListener('submit', event => {
    event.preventDefault(); const href = $('#page-link-url').value.trim();
    if (!validLink(href)) { message('#page-link-error', 'Enter a valid https, http, mailto or site-relative address.'); return; }
    editor.chain().focus().extendMarkRange('link').setLink({ href }).run(); $('#page-link-dialog').close(); sync();
  });
  $('#page-link-remove').addEventListener('click', () => { editor.chain().focus().extendMarkRange('link').unsetLink().run(); $('#page-link-dialog').close(); sync(); });
  $('#page-image-form').addEventListener('submit', async event => {
    event.preventDefault(); message('#page-image-error', '');
    const file = $('#page-image-file').files[0], alt = $('#page-image-alt').value.trim();
    const width = imageDimension($('#page-image-width').value), align = $('#page-image-align').value;
    if (!alt) { message('#page-image-error', 'Add alternative text describing the image.'); return; }
    if ($('#page-image-width').value !== '' && width == null) { message('#page-image-error', 'Enter a whole-number width from 1 to 10,000 pixels, or leave it blank.'); return; }
    if (!['none', 'left'].includes(align)) { message('#page-image-error', 'Choose a supported image layout.'); return; }
    if (file && (!['image/png','image/jpeg','image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024)) { message('#page-image-error', 'Choose a PNG, JPEG or WebP file no larger than 5 MiB.'); return; }
    if (!file && !imageSource) { message('#page-image-error', 'Choose an image file.'); return; }
    const generation = epoch; busy = true; sync(); $('#page-image-form').inert = true;
    $('#page-image-dialog').querySelector('[data-page-close]').disabled = true;
    try {
      const src = file ? (await window.neuroAdmin.upload('pages/media', file)).url : imageSource;
      if (generation !== epoch || !signedIn) throw new Error('Your session ended. Sign in again.');
      if (!src.startsWith('/page-media/')) throw new Error('The server returned an invalid image address.');
      editor.commands.focus();
      const height = !file && width === imageDimension(imageAttributes.width) ? imageDimension(imageAttributes.height) : null;
      const attributes = { src, alt, width, height, align };
      if (imageSource && imagePosition != null) editor.chain().setNodeSelection(imagePosition).updateAttributes('image', attributes).run();
      else editor.commands.setImage(attributes);
      $('#page-image-dialog').close();
    } catch (error) { message('#page-image-error', error.message); }
    finally { busy = false; $('#page-image-form').inert = false; $('#page-image-dialog').querySelector('[data-page-close]').disabled = false; sync(); }
  });
  $('#page-image-dialog').addEventListener('cancel', event => { if (busy) event.preventDefault(); });
  window.addEventListener('neuro:admin-session', event => {
    signedIn = !!event.detail?.signedIn;
    if (!signedIn) { epoch++; listVersion++; current = null; baseline = ''; loading = true; editor.commands.clearContent(false); loading = false; form.reset(); $('#page-editor-view').hidden = true; $('#pages-list-view').hidden = false; $('#pages-list').replaceChildren(); }
    else if (!$('#tab-pages').hidden) loadList();
  });
  window.addEventListener('neuro:admin-tab', event => { if (event.detail?.tab === 'pages' && !$('#page-editor-view').hidden) sync(); else if (event.detail?.tab === 'pages') loadList(); });
  signedIn = !$('#admin-app').hidden;
  baseline = fingerprint(); sync();
  if (signedIn && !$('#tab-pages').hidden) loadList();
})();
