const {test}=require('node:test');const assert=require('node:assert/strict');
const {Recorder,localVoice}=require('../clinical_sim/static/voice.js');
const tick=()=>new Promise(r=>setImmediate(r));
function fixture(upload=async()=> 'Synthetic transcript') {
  let stopped=0;const drafts=[];const phases=[];
  class FakeRecorder {
    static isTypeSupported(t) {return t.startsWith('audio/webm');}
    constructor(){this.state='inactive';}
    start(){this.state='recording';}
    stop(){this.state='inactive';queueMicrotask(()=>{this.ondataavailable({data:new Blob(['synthetic audio'])});this.onstop();});}
  }
  const stream={getTracks:()=>[{stop:()=>stopped++}]};
  const r=new Recorder({MediaRecorder:FakeRecorder,mediaDevices:{getUserMedia:async()=>stream},upload,
    onState:(s,m)=>phases.push(s),onTranscript:t=>drafts.push(t)});
  return {r,drafts,phases,stream,stopped:()=>stopped};
}
test('stop releases microphone and returns draft only',async()=>{
 const f=fixture();await f.r.start();assert.equal(f.r.phase,'recording');f.r.stop();await tick();
 assert.deepEqual(f.drafts,['Synthetic transcript']);assert.equal(f.r.phase,'idle');assert.equal(f.stopped(),1);
});
test('cancel prevents upload',async()=>{
 let uploads=0;const f=fixture(async()=>{uploads++;return 'wrong';});await f.r.start();f.r.cancel();await tick();
 assert.equal(uploads,0);assert.deepEqual(f.drafts,[]);assert.equal(f.stopped(),1);
});
test('cancel discards late response after case switch',async()=>{
 let complete;const f=fixture(()=>new Promise(r=>complete=r));await f.r.start();f.r.stop();await tick();
 f.r.cancel();complete('old patient question');await tick();assert.deepEqual(f.drafts,[]);
});
test('late microphone permission is released after cancellation',async()=>{
 let grant;const f=fixture();f.r.mediaDevices.getUserMedia=()=>new Promise(r=>grant=r);
 const pending=f.r.start();f.r.cancel();grant(f.stream);await pending;assert.equal(f.stopped(),1);assert.deepEqual(f.drafts,[]);
});
test('permission denial leaves typing available',async()=>{
 const f=fixture();f.r.mediaDevices.getUserMedia=async()=>{throw Object.assign(new Error(),{name:'NotAllowedError'});};
 await f.r.start();assert.equal(f.r.phase,'idle');assert.deepEqual(f.drafts,[]);
});
test('playback selects only a local English voice',()=>{
 const local={localService:true,lang:'en-AU'};
 assert.equal(localVoice({getVoices:()=>[{localService:false,lang:'en-US'},local]}),local);
 assert.equal(localVoice({getVoices:()=>[{localService:false,lang:'en-US'}]}),undefined);
});
