import { build } from 'esbuild';
import { readFile, writeFile } from 'node:fs/promises';
const packages = ['@tiptap/core', '@tiptap/starter-kit', '@tiptap/extension-table', '@tiptap/extension-image', '@tiptap/pm', 'prosemirror-state', 'prosemirror-view', 'prosemirror-model', 'prosemirror-transform', 'prosemirror-commands', 'prosemirror-history', 'prosemirror-keymap', 'prosemirror-schema-list', 'prosemirror-tables', 'prosemirror-inputrules', 'prosemirror-dropcursor', 'prosemirror-gapcursor', 'orderedmap', 'rope-sequence', 'w3c-keyname'];
let licenses = 'NeuroReadout page editor — bundled third-party software\n\nTiptap and ProseMirror are MIT-licensed. Runtime code is bundled locally; no CDN is used.\n';
for (const name of packages) {
  const root = new URL(`./node_modules/${name}/`, import.meta.url);
  const metadata = JSON.parse(await readFile(new URL('package.json', root), 'utf8'));
  let license = '';
  for (const filename of ['LICENSE', 'LICENSE.md', 'LICENSE.txt']) {
    try { license = await readFile(new URL(filename, root), 'utf8'); break; } catch {}
  }
  if (!license) throw new Error(`License missing: ${name}`);
  licenses += `\n--- ${name} ${metadata.version} ---\n${license}\n`;
}
await build({ entryPoints: [new URL('./pages-editor.js', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')], outfile: new URL('../static/admin-pages.js', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), bundle: true, minify: true, target: ['es2020'], format: 'iife', legalComments: 'eof', banner: {js: '/* NeuroReadout page editor. Tiptap / ProseMirror (MIT). See admin-pages.LICENSE.txt. */'} });
await writeFile(new URL('../static/admin-pages.LICENSE.txt', import.meta.url), licenses);
console.log('Built static/admin-pages.js and bundled license attribution.');
