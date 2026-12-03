// Render the checked-in Graphviz sources using installed @viz-js/viz and sharp.
// NODE_PATH may point to the desktop bundled node_modules directory.
const fs = require('node:fs');
const path = require('node:path');
require('node:child_process').execFileSync('python3',[path.resolve(__dirname,'draw_harness_overview.py')],{cwd:path.resolve(__dirname,'..')});
const { instance } = require('@viz-js/viz');
const sharp = require('sharp');
(async () => {
  const viz = await instance();
  for (const name of ['harness-technical','harness-loop']) {
    const root = path.resolve(__dirname,'../docs/diagrams',name);
    const svg = name === 'harness-technical' ? fs.readFileSync(root+'.svg','utf8') : viz.renderString(fs.readFileSync(root+'.dot','utf8'),{format:'svg',engine:'dot'});
    fs.writeFileSync(root+'.svg',svg);
    await sharp(Buffer.from(svg)).resize({width:2200}).png().toFile(root+'.png');
    console.log(name, await sharp(root+'.png').metadata().then(({width,height})=>({width,height})));
  }
})().catch(error=>{console.error(error);process.exitCode=1});
