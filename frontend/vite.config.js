import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const root = fileURLToPath(new URL('.', import.meta.url));
const worker = new URL('./service-worker.js', import.meta.url);
const icons = ['icon-192.png', 'icon-512.png'];
const readIcon = (name) => readFileSync(new URL('./icons/' + name, import.meta.url));

export default defineConfig({
  root,
  server: { host: 'localhost', port: 5175, strictPort: true },
  preview: { host: 'localhost', port: 5175, strictPort: true },
  plugins: [
    react(),
    tailwindcss(),
    {
      name: 'finmate-v5-shell',
      configureServer(server) {
        server.middlewares.use((request, response, next) => {
          const name = (request.url || '').slice(1);
          if (!icons.includes(name)) return next();
          response.setHeader('Content-Type', 'image/png');
          response.end(readIcon(name));
        });
      },
      generateBundle(_, bundle) {
        for (const name of icons) this.emitFile({ type: 'asset', fileName: name, source: readIcon(name) });
        const assets = Object.keys(bundle).filter((name) => name.startsWith('assets/'));
        const version = createHash('sha256').update(assets.join('\n')).digest('hex').slice(0, 12);
        this.emitFile({
          type: 'asset', fileName: 'sw.js',
          source: 'const BUILD = ' + JSON.stringify({ version, assets: assets.map((name) => '/' + name) })
            + ';\n' + readFileSync(worker, 'utf8'),
        });
      },
    },
  ],
});
