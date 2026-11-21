import {fileURLToPath} from 'node:url';
import {rolldown} from 'rolldown';

const jsDecoder = fileURLToPath(new URL(
  './node_modules/meshoptimizer/meshopt_decoder_reference.js', import.meta.url,
));

// Keep the pinned globe widget's credits and canvas feature check compatible
// with the workbench's external-only styles. These transforms affect this
// browser bundle alone. A changed upstream stylesheet must be reviewed.
function globeAssets() {
  return {
    name: 'aps-globe-assets',
    resolveId(id) {
      if (id === 'meshoptimizer') return jsDecoder;
    },
    transform(source, id) {
      if (id.endsWith('/Core/FeatureDetection.js')) {
        const probe = /canvas\.setAttribute\(\s*"style",\s*"image-rendering: -moz-crisp-edges;" \+ "image-rendering: pixelated;",\s*\);/;
        if (!probe.test(source)) this.error('Unrecognized Cesium canvas feature check');
        return source.replace(probe,
          'canvas.style.imageRendering = "-moz-crisp-edges"; canvas.style.imageRendering = "pixelated";');
      }
      if (!id.endsWith('/Scene/CreditDisplay.js')) return;
      const template = source.match(/const style = \/\*css\*\/ `([\s\S]+?)`;/);
      if (!template || !source.includes('  appendCss(container);')) {
        this.error('Unrecognized Cesium credit stylesheet');
      }
      const css = template[1].replace(/\$\{(\w+)\}/g, (_, name) => {
        const value = source.match(new RegExp('^const ' + name + ' = ("#[a-fA-F0-9]+"|[0-9]+);$', 'm'));
        if (!value) this.error('Unrecognized Cesium style constant ' + name);
        return String(JSON.parse(value[1]));
      });
      this.emitFile({type: 'asset', fileName: 'credits.css', source: css +
        '\n.cesium-credit-logoContainer img { vertical-align: -7px; }\n'});
      return source.replace('  appendCss(container);', '')
        .replace(' style="vertical-align: -7px"', '');
    },
  };
}

// Only the globe, picked positions and lines are needed for the orbit panel.
const bundle = await rolldown({
  input: 'orbit-runtime.mjs',
  platform: 'browser',
  plugins: [globeAssets()],
});
try {
  await bundle.write({dir: 'dist/cesium', format: 'esm', entryFileNames: 'orbit-engine.mjs', minify: true});
} finally {
  await bundle.close();
}
