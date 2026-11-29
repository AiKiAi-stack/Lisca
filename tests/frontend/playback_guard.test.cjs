const test = require('node:test');
const assert = require('node:assert/strict');
const {CaptionPlaybackGuard} = require('../../lisca/web/static/playback_guard.js');

test('local caption holds share two seconds across faults and exclude source buffering', () => {
  const guard = new CaptionPlaybackGuard();
  const tick = (now, time, limit, extra = {}) =>
    guard.tick({now, time, limit, ready:true, userPaused:false, ...extra});
  guard.captionProgress('opening', 0, 4, 0);
  assert.equal(tick(100, 4, 4), 'hold');
  guard.captionProgress('next', 4, 8, 850);
  assert.equal(tick(850, 4, 8), 'resume');
  assert.equal(tick(900, 4.1, 8), 'none');
  guard.captionProgress('later', 8, 10, 1600);
  assert.equal(tick(1600, 4.8, 10), 'recovered');
  assert.equal(tick(7000, 10, 10), 'hold');
  assert.equal(tick(7250, 10, 10, {sourceBuffering:true}), 'none');
  assert.equal(tick(14250, 10, 10), 'none');
  assert.equal(tick(15249, 10, 10), 'none');
  assert.equal(tick(15250, 10, 10), 'degrade');
  assert.equal(guard.heldForSessionMs, 2000);
});

test('whole-sentence preparation holds before playback without spending the live fault budget',()=>{
  const guard=new CaptionPlaybackGuard();
  guard.reset({now:0,live:true});
  guard.prepare({now:0,maxWaitMs:15000});
  assert.equal(guard.tick({now:0,time:0,limit:0,ready:false,userPaused:false}),'hold');
  assert.equal(guard.tick({now:6000,time:0,limit:0,ready:false,userPaused:false}),'none');
  assert.equal(guard.degraded,false);
  guard.captionProgress('first',0,4,6000);
  assert.equal(guard.tick({now:6100,time:0,limit:4,ready:true,userPaused:false}),'resume');
  assert.equal(guard.heldForSessionMs,0);
  assert.equal(guard.tick({now:7000,time:4,limit:4,ready:true,userPaused:false}),'hold');
  assert.equal(guard.tick({now:9000,time:4,limit:4,ready:true,userPaused:false}),'degrade');
});

test('draft progress cannot renew the absolute preparation deadline',()=>{
  const guard=new CaptionPlaybackGuard();
  guard.reset({now:0,live:true});
  guard.prepare({now:0,maxWaitMs:15000});
  guard.progress(20,14999);
  assert.equal(guard.tick({now:15000,time:0,limit:20,ready:false,userPaused:false}),'preparation_timeout');
  assert.equal(guard.tick({now:16000,time:0,limit:20,ready:false,userPaused:false}),'none');
});

test('preparation cannot resume beyond a finite playback ceiling at the current position',()=>{
 for(const limit of [0,-.1]){
  const guard=new CaptionPlaybackGuard();
  guard.reset({now:0,live:true});guard.prepare({now:0,maxWaitMs:15000});
  guard.captionProgress('future',5,7,0);
  assert.equal(guard.tick({now:0,time:0,limit,ready:true,userPaused:false}),'hold');
  assert.equal(guard.tick({now:2100,time:0,limit,ready:true,userPaused:false}),'none');
  assert.equal(guard.tick({now:14999,time:0,limit,ready:true,userPaused:false}),'none');
  assert.equal(guard.tick({now:15000,time:0,limit,ready:true,userPaused:false}),'preparation_timeout');
 }
 const unbuffered=new CaptionPlaybackGuard();
 unbuffered.prepare({now:0,maxWaitMs:15000});unbuffered.captionProgress('first',.76,2,0);
 assert.equal(unbuffered.tick({now:100,time:0,limit:null,ready:true,userPaused:false}),'resume');
});

test('a user pause suspends preparation and resetting the source discards its deadline',()=>{
  const guard=new CaptionPlaybackGuard();
  guard.reset({now:0,live:true});
  guard.prepare({now:0,maxWaitMs:15000});
  guard.tick({now:1000,time:0,limit:0,ready:false,userPaused:true});
  assert.equal(guard.tick({now:21000,time:0,limit:0,ready:false,userPaused:false}),'hold');
  guard.reset({now:22000,live:true});
  assert.equal(guard.tick({now:23000,time:10,limit:20,ready:true,userPaused:false}),'none');
});

test('an audio feed watermark alone does not end a degraded live caption fault', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});

  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:10, limit:10, ready:true, userPaused:false}), 'degrade');
  assert.equal(guard.tick({now:2100, time:10, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.degraded, true);
});

test('feed progress cannot clear the original two-second hold budget', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});

  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:1900, time:10, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2000, time:10, limit:20, ready:true, userPaused:false}), 'degrade');
});

test('a live fault recovers only after caption coverage catches up and continues advancing', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});

  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:10, limit:10, ready:true, userPaused:false}), 'degrade');
  guard.captionProgress('sentence-1', 10, 10.4, 2100);
  assert.equal(guard.tick({now:2100, time:10.2, limit:20, ready:true, userPaused:false}), 'none');
  guard.captionProgress('sentence-2', 10.4, 11, 2200);
  assert.equal(guard.tick({now:2200, time:10.3, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2300, time:10.4, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2400, time:10.5, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2500, time:10.6, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2600, time:10.7, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2700, time:10.8, limit:20, ready:true, userPaused:false}), 'recovered');
  assert.equal(guard.degraded, false);
});

test('a recovered caption fault stays degraded until buffered audio also stays ahead', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:10, limit:10, ready:true, userPaused:false}), 'degrade');
  guard.captionProgress('sentence-1', 10, 11, 2100);
  assert.equal(guard.tick({now:2100, time:10.1, limit:10.5, ready:true, userPaused:false}), 'none');
  guard.captionProgress('sentence-2', 11, 12, 2200);
  assert.equal(guard.tick({now:2200, time:10.2, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2300, time:10.3, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2400, time:10.4, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2500, time:10.5, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2600, time:10.6, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2700, time:10.7, limit:10.5, ready:true, userPaused:false}), 'none');
  assert.equal(guard.degraded, true);
  assert.equal(guard.tick({now:2800, time:10.8, limit:20, ready:true, userPaused:false}), 'recovered');
});

test('short caption catch-ups charge the same live fault hold budget', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  guard.captionProgress('sentence-a', 9.5, 10.5, 500);
  assert.equal(guard.tick({now:500, time:10, limit:20, ready:true, userPaused:false}), 'resume');
  assert.equal(guard.tick({now:700, time:10.2, limit:10.2, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2199, time:10.2, limit:10.2, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2200, time:10.2, limit:10.2, ready:true, userPaused:false}), 'degrade');
  assert.equal(guard.degraded, true);
});

test('a future isolated caption does not cover the current playback time', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  guard.captionProgress('future', 20, 22, 100);
  assert.equal(guard.tick({now:100, time:10, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.holdAt, 0);
});

test('forward caption ranges can recover without per-second subtitle callbacks', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:10, limit:10, ready:true, userPaused:false}), 'degrade');
  guard.captionProgress('sentence-b', 10, 12, 2100);
  assert.equal(guard.tick({now:2100, time:10.1, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:3900, time:11.8, limit:20, ready:true, userPaused:false}), 'none');
  guard.captionProgress('sentence-c', 12, 13, 4000);
  assert.equal(guard.tick({now:4000, time:11.9, limit:20, ready:true, userPaused:false}), 'recovered');
});

test('one late short caption does not clear a live caption fault', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:1.8, limit:1.8, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:1.8, limit:1.8, ready:true, userPaused:false}), 'degrade');
  guard.captionProgress('late-sentence', 1.5, 2.5, 2100);
  assert.equal(guard.tick({now:2100, time:1.8, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2200, time:1.9, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2300, time:2, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2400, time:2.1, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2500, time:2.2, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2600, time:2.3, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2700, time:2.4, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2800, time:2.5, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.degraded, true);
});

test('lost timed coverage restarts a live caption fault even while feed stays ahead', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:true, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:2000, time:10, limit:10, ready:true, userPaused:false}), 'degrade');
  guard.captionProgress('sentence-1', 10, 11, 2100);
  assert.equal(guard.tick({now:2100, time:10.1, limit:20, ready:true, userPaused:false}), 'none');
  guard.captionProgress('sentence-2', 11, 12, 2200);
  assert.equal(guard.tick({now:2200, time:10.2, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2300, time:10.3, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2400, time:10.4, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2500, time:10.5, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2600, time:10.6, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:2700, time:10.7, limit:20, ready:true, userPaused:false}), 'recovered');
  assert.equal(guard.degraded, false);
  assert.equal(guard.tick({now:2800, time:12.3, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.tick({now:3400, time:12.9, limit:20, ready:true, userPaused:false}), 'degrade');
  assert.equal(guard.degraded, true);
});

test('live caption holds share a two-second wait budget across recovered fault episodes', () => {
  const guard = new CaptionPlaybackGuard();
  let now = 0;
  let time = 10;
  let waitMs = 0;
  guard.reset({now, live:true});

  assert.equal(guard.tick({now, time, limit:time, ready:false, userPaused:false}), 'hold');
  now += 2000;
  waitMs += 2000;
  assert.equal(guard.tick({now, time, limit:time, ready:false, userPaused:false}), 'degrade');

  // The player resumes at 1x; advancing the source clock does not erase its wait debt.
  now += 100; time += 0.1;
  guard.captionProgress('first-a', 10, 11, now);
  assert.equal(guard.tick({now, time, limit:20, ready:true, userPaused:false}), 'none');
  now += 200; time += 0.2;
  guard.captionProgress('first-b', 11, 12, now);
  assert.equal(guard.tick({now, time, limit:20, ready:true, userPaused:false}), 'none');
  for (let i = 0; i < 4; i++) {
    now += 100;
    time += 0.1;
    const action = guard.tick({now, time, limit:20, ready:true, userPaused:false});
    assert.equal(action, i === 3 ? 'recovered' : 'none');
  }

  assert.equal(Math.round(now - (time - 10) * 1000), 2000);
  now += 500;
  assert.equal(guard.tick({now, time, limit:20, ready:true, userPaused:true}), 'none');
  now += 5000;
  assert.equal(guard.tick({now, time, limit:20, ready:true, userPaused:true}), 'none');
  now += 1;
  assert.equal(guard.tick({now, time, limit:20, ready:true, userPaused:false}), 'none');
  assert.equal(guard.heldForSessionMs, 2000);

  // A later live caption boundary must not add another full episode of application wait.
  const nextFault = guard.tick({now, time, limit:time, ready:true, userPaused:false});
  assert.equal(nextFault, 'degrade');
  assert.equal(waitMs, 2000);
  assert.equal(guard.heldForSessionMs, 2000);

  // A new source session receives its own bounded initial wait.
  guard.reset({now, live:true});
  assert.equal(guard.tick({now, time, limit:time, ready:true, userPaused:false}), 'hold');
});

test('source buffering does not consume the live application hold or progress timeout', () => {
  const guard = new CaptionPlaybackGuard();
  guard.reset({now:0, live:true});
  assert.equal(guard.tick({now:0, time:10, limit:10, ready:false, userPaused:false}), 'hold');
  assert.equal(guard.tick({now:500, time:10, limit:10, ready:false, userPaused:false, sourceBuffering:true}), 'none');
  assert.equal(guard.tick({now:20000, time:10, limit:10, ready:false, userPaused:false, sourceBuffering:true}), 'none');
  assert.equal(guard.tick({now:20000, time:10, limit:10, ready:false, userPaused:false}), 'none');
  assert.equal(guard.tick({now:21499, time:10, limit:10, ready:false, userPaused:false}), 'none');
  assert.equal(guard.tick({now:21500, time:10, limit:10, ready:false, userPaused:false}), 'degrade');
  assert.equal(guard.heldForSessionMs, 2000);
});

test('live startup uses its media hold budget instead of the local 15s recognition timeout',()=>{
 const {CaptionPlaybackGuard}=require('../../lisca/web/static/playback_guard.js');
 const guard=new CaptionPlaybackGuard();guard.reset({now:0,live:true});
 assert.equal(guard.tick({now:16000,time:15,limit:15,ready:false,userPaused:false}),'hold');
 assert.equal(guard.tick({now:18000,time:15,limit:15,ready:false,userPaused:false}),'degrade');
 assert.equal(guard.failed,false);
});

test('repeated silence and duplicate captions cannot renew the local recognition deadline',()=>{
 const guard=new CaptionPlaybackGuard();
 guard.reset({now:0,live:false});
 guard.verifiedSilence(10,20,1000);
 guard.captionProgress('same',10,20,1100);
 guard.captionProgress('same',10,20,5000);
 guard.progress(20,9000);
 guard.verifiedSilence(10,20,10000);
 assert.equal(guard.tick({now:16100,time:20,limit:24,ready:true,userPaused:false}),'timeout');
});

test('a genuine 15s stall after verified silence still times out',()=>{
 const guard=new CaptionPlaybackGuard();
 guard.reset({now:0,live:false});
 guard.captionProgress('spoken',0,10,1000);
 guard.verifiedSilence(10,14,2000);
 assert.equal(guard.tick({now:16999,time:10,limit:14,ready:true,userPaused:false}),'none');
 assert.equal(guard.tick({now:17000,time:10,limit:14,ready:true,userPaused:false}),'timeout');
});
