// Local browser frame-cadence probe, not a physical GPU/render FPS certification.
import { chromium } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
const base=process.env.PM_BROWSER_URL || 'http://127.0.0.1:8000';
const browser=await chromium.launch({headless:true,args:['--enable-webgl','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
try {
  const page=await browser.newPage({viewport:{width:1920,height:1080}});
  await page.goto(base+'/explore');
  await page.getByRole('button',{name:/^Inspect /}).first().waitFor({timeout:20000});
  const canvas=page.locator('.maplibregl-canvas');
  await canvas.scrollIntoViewIfNeeded();
  const box=await canvas.boundingBox();
  if(!box) throw Error('Map canvas unavailable');
  const frames=page.evaluate(()=>new Promise(resolve=>{
    const times=[]; const start=performance.now();
    const step=t=>{times.push(t);if(t-start<2500)requestAnimationFrame(step);else resolve(times)};
    requestAnimationFrame(step);
  }));
  await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
  await page.mouse.down();
  for(let i=0;i<60;i++){
    await page.mouse.move(box.x+box.width/2+Math.sin(i/8)*80,box.y+box.height/2+Math.cos(i/8)*30);
  }
  await page.mouse.up();
  const times=await frames;
  const duration=(times.at(-1)-times[0])/1000;
  const fps=(times.length-1)/duration;
  const report={browser:browser.version(),viewport:[1920,1080],renderer:'headless Chromium SwiftShader software WebGL',measurement:'requestAnimationFrame cadence during pointer drag; not GPU render count',frames:times.length,duration_seconds:duration,fps,threshold:30,met:fps>=30};
  await writeFile(process.env.PM_PERF_OUTPUT || 'test-results/map-performance.json',JSON.stringify(report,null,2)+'\n');
  console.log(report);
}finally{await browser.close()}
