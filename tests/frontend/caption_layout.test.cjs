const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const {CaptionLayout}=require('../../lisca/web/static/caption_presenter.js');
const ISSUE103=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/issue103-seq21340.json'),'utf8'));

function measure(text){
 return Array.from(text).reduce((sum,char)=>sum+(/\p{Script=Han}/u.test(char)?20:10),0);
}
function words(text){
 return Array.from(text.matchAll(/[\p{Script=Latin}\p{N}]+(?:[-’'][\p{Script=Latin}\p{N}]+)*/gu),match=>match[0].toLowerCase());
}
function withoutSpaces(text){return text.replace(/\s+/gu,'');}
function assertPages(pages,maxWidth){
 assert.ok(pages.length>1);
 for(const page of pages){
  const lines=page.text.split('\n');
  assert.ok(lines.length<=2, page.text);
  for(const line of lines) assert.ok(measure(line)<=maxWidth, line);
 }
}

test('preview pagination preserves English words across mixed-language switching and narrow screens',()=>{
 const english='Researchers tested a durable laboratory filter, recorded pressure readings at several flow rates, and compared clean water samples with untreated controls.';
 const mixed="I think it's amazing; filters feel good for sports, 每天客流量大概在100多组的样子，然后成交率达到25%左右。";
 for(const [text,maxWidth] of [[english,140],[mixed,140],[mixed,76]]){
  const pages=CaptionLayout.paginateText(text,{maxWidth,measureText:measure,maxLines:2});
  assertPages(pages,maxWidth);
  assert.equal(withoutSpaces(pages.map(page=>page.text).join(' ')),withoutSpaces(text));
  assert.deepEqual(words(pages.map(page=>page.text).join(' ')),words(text));
 }
});

test('tail balancing does not count carried soft wraps as one rendered row',()=>{
 const text='Journalists reported on a regional flood response, reviewing public records and speaking with families, first responders, and local officials.';
 const narrowMeasure=value=>Array.from(value).reduce((sum,char)=>sum+(/[il]/u.test(char)?4:8),0);
 const pages=CaptionLayout.paginateText(text,{maxWidth:80,measureText:narrowMeasure,maxLines:2});
 assert.ok(pages.length>1);
 for(const page of pages){
  const rows=page.text.split('\n');
  assert.ok(rows.length<=2,page.text);
  for(const row of rows)assert.ok(narrowMeasure(row)<=80,row);
 }
 assert.equal(withoutSpaces(pages.map(page=>page.text).join(' ')),withoutSpaces(text));
 assert.deepEqual(words(pages.map(page=>page.text).join(' ')),words(text));
});

test('timed pagination keeps complete ASR words and maps pages to their actual word times',()=>{
 const text='The durable filter works well.';
 const spans=[
  {beg:0.0,end:0.2,rawStart:0,rawEnd:3},
  {beg:0.3,end:0.7,rawStart:4,rawEnd:11},
  {beg:0.8,end:1.1,rawStart:12,rawEnd:18},
  {beg:1.2,end:1.4,rawStart:19,rawEnd:24},
  {beg:1.5,end:1.8,rawStart:25,rawEnd:30},
 ];
 const pages=CaptionLayout.paginateTimedWords(text,spans,
  {maxWidth:80,measureText:measure,maxLines:2});
 assertPages(pages,80);
 assert.equal(withoutSpaces(pages.map(page=>page.text).join(' ')),withoutSpaces(text));
 assert.deepEqual(words(pages.map(page=>page.text).join(' ')),words(text));
 assert.equal(pages[0].beg,0);
 assert.equal(pages.at(-1).end,1.8);
 for(let i=0;i<pages.length;i++){
  assert.ok(pages[i].end>pages[i].beg);
  if(i) assert.ok(pages[i].beg>=pages[i-1].beg);
 }
});

test('character timestamps paginate the complete Chinese words from the sentence',()=>{
 const text='我们正关注未来发展趋势和后续安排';
 const spans=Array.from(text,(_,i)=>({beg:i,end:i+1,rawStart:i,rawEnd:i+1}));
 const pages=CaptionLayout.paginateTimedWords(text,spans,
  {maxWidth:4,measureText:value=>Array.from(value).length,maxLines:2});
 assert.deepEqual(pages.map(page=>page.text),['我们正\n关注未来','发展趋势\n和后续','安排']);
 assert.deepEqual(pages.map(page=>[page.beg,page.end]),[[0,7],[7,14],[14,16]]);
 assert.equal(withoutSpaces(pages.map(page=>page.text).join('')),text);
});

test('long prepared sentences prefer clause punctuation for their page boundary',()=>{
 const text='我们关注发展，研究未来趋势。';
 const options={maxWidth:6,measureText:value=>Array.from(value).length,maxLines:2};
 const spans=Array.from(text,(_,i)=>({beg:i,end:i+1,rawStart:i,rawEnd:i+1}));
 for(const pages of [CaptionLayout.paginateText(text,options),
   CaptionLayout.paginateTimedWords(text,spans,options)]) {
  assert.deepEqual(pages.map(page=>page.text),['我们关注\n发展，','研究未来\n趋势。']);
 }
});

test('mixed captions keep quantities and named Latin spellings across rows and pages',()=>{
 const text="今天达到25℃，OpenAI's GPT-4.1达到3.5kg。";
 const spans=Array.from(text,(_,i)=>({beg:i,end:i+1,rawStart:i,rawEnd:i+1}));
 for(const pages of [CaptionLayout.paginateText(text,{maxWidth:10,measureText:s=>s.length,maxLines:2}),
   CaptionLayout.paginateTimedWords(text,spans,{maxWidth:10,measureText:s=>s.length,maxLines:2})]) {
  assert.equal(withoutSpaces(pages.map(page=>page.text).join('')),withoutSpaces(text));
  for(const protectedUnit of ['25℃',"OpenAI's",'GPT-4.1','3.5kg'])
   assert.ok(pages.some(page=>page.text.split('\n').some(row=>row.includes(protectedUnit))),
    `${protectedUnit}: ${JSON.stringify(pages)}`);
 }
});

test('a unit wider than a whole page uses an explicit ordered grapheme fallback',()=>{
 const text='internationalization';
 const pages=CaptionLayout.paginateTimedWords(text,[{beg:2,end:6,rawStart:0,rawEnd:20}],
  {maxWidth:4,measureText:value=>value.length,maxLines:2});
 assert.deepEqual(pages.map(page=>page.text),['inte\nrnat','iona\nliza','tion']);
 assert.equal(pages[0].beg,2);
 assert.equal(pages.at(-1).end,6);
 for(let index=0;index<pages.length;index++) {
  assert.equal(pages[index].splitUnit,true);
  assert.equal(pages[index].timing,'estimated');
  if(index) assert.equal(pages[index].beg,pages[index-1].end);
 }
});

test('Chinese measurement units stay attached to their quantity',()=>{
 const text='每组需要25公斤，客流达到100多组。';
 const options={maxWidth:5,measureText:value=>value.length,maxLines:2};
 const spans=Array.from(text,(_,i)=>({beg:i,end:i+1,rawStart:i,rawEnd:i+1}));
 for(const pages of [CaptionLayout.paginateText(text,options),CaptionLayout.paginateTimedWords(text,spans,options)])
  for(const unit of ['25公斤','100多组'])
   assert.ok(pages.some(page=>page.text.split('\n').some(row=>row.includes(unit))),
    `${unit}: ${JSON.stringify(pages)}`);
});

test('news caption rows and pages keep 女尸 and 失联 complete with character timestamps',()=>{
 const text='广州女大学生登山失联4天，警方找到疑似女尸。';
 const spans=Array.from(text,(_,i)=>({beg:i,end:i+1,rawStart:i,rawEnd:i+1}));
 for(const maxWidth of [4,6,8]){
  const options={maxWidth,measureText:value=>Array.from(value).length,maxLines:2};
  for(const pages of [CaptionLayout.paginateText(text,options),CaptionLayout.paginateTimedWords(text,spans,options)]){
   assert.equal(withoutSpaces(pages.map(page=>page.text).join('')),text);
   for(const word of ['失联','女尸'])
    assert.ok(pages.some(page=>page.text.split('\n').some(row=>row.includes(word))),
     `${word}: ${JSON.stringify(pages)}`);
  }
 }
});

test('cold long-caption pagination stays bounded and preserves every word',()=>{
 const modulePath=JSON.stringify(require.resolve('../../lisca/web/static/caption_presenter.js'));
 const script=`
  const {CaptionLayout}=require(${modulePath});
  const text=Array(1000).fill('laboratory').join(' ');
  const measure=value=>Array.from(value).length*10;
  const pages=CaptionLayout.paginateText(text,{maxWidth:180,measureText:measure,maxLines:2});
  const actual=pages.flatMap(page=>page.text.split(/\\s+/u).filter(Boolean));
  if(actual.length!==1000||actual.some(word=>word!=='laboratory'))process.exit(2);
  if(pages.some(page=>page.text.split('\\n').length>2||page.text.split('\\n').some(line=>measure(line)>180)))process.exit(3);
 `;
 const child=spawnSync(process.execPath,['-e',script],{encoding:'utf8',timeout:5000});
 assert.equal(child.error?.code,undefined,'1000-word cold pagination must finish within five seconds');
 assert.equal(child.status,0,child.stderr||`child exited ${child.status}`);
});

// Node substitute for Canvas 2D metrics: deterministic, so fixture weights are
// stable. It does not model real font shaping or browser timing; the call and
// font-setter counters are the cost evidence.
function installCanvas(){
 const canvases=[];
 globalThis.document={createElement(){
  let font='10px sans-serif';
  let fontSets=0;
  let scale=1;
  const requested=[];
  const context={
   get font(){return font;},
   set font(value){font=value;fontSets++;},
   measureText(value){
    requested.push(value);
    const size=(Number.parseFloat(String(font).match(/([\d.]+)px/)?.[1])||30)*scale;
    const width=Array.from(value).reduce((sum,char)=>sum+(/[^\x00-\xff]/u.test(char)?size:size*.55),0);
    return {width};
   },
  };
  canvases.push({fontSets:()=>fontSets,requested:()=>requested.slice(),setScale:value=>{scale=value;}});
  return {getContext:()=>context};
 }};
 return canvases;
}
function freshLayout(){
 delete require.cache[require.resolve('../../lisca/web/static/caption_presenter.js')];
 return require('../../lisca/web/static/caption_presenter.js').CaptionLayout;
}
function measurerFor(layout,config,canvases,byKey){
 const key=`${config.font}|${config.letterSpacing}`;
 const before=canvases.length;
 const measureText=layout.createTextMeasurer(config.font,config.letterSpacing);
 if(canvases.length>before) byKey.set(key,canvases.at(-1));
 assert.ok(byKey.has(key),`missing canvas for ${key}`);
 return {measureText,canvas:byKey.get(key)};
}

test('issue103 seq21340 timed pagination keeps baseline pages with far fewer native measurements',()=>{
 const canvases=installCanvas();
 const layout=freshLayout();
 try{
  const byKey=new Map();
  for(const config of ISSUE103.timed){
   const {measureText,canvas}=measurerFor(layout,config,canvases,byKey);
   const before=canvas.requested().length;
   const pages=layout.paginateTimedWords(ISSUE103.source.text,ISSUE103.source.alignedWords,
    {maxWidth:config.maxWidth,measureText,maxLines:config.maxLines});
   assert.deepEqual(pages,config.pages,config.id);
   const calls=canvas.requested().slice(before);
   assert.ok(calls.length<config.baselineNativeMeasureTextCalls,
    `${config.id}: ${calls.length} native measurements, baseline ${config.baselineNativeMeasureTextCalls}`);
   assert.equal(new Set(calls).size,calls.length,`${config.id}: duplicate native measurement within one pagination call`);
  }
  // Two font/spacing keys in this fixture, and each private canvas sets its font once.
  assert.equal(canvases.length,2);
  assert.equal(canvases.reduce((sum,canvas)=>sum+canvas.fontSets(),0),2);
 } finally { delete globalThis.document; }
});

test('issue103 seq21340 plain pagination keeps baseline pages and shares measurements',()=>{
 const canvases=installCanvas();
 const layout=freshLayout();
 try{
  const byKey=new Map();
  for(const config of ISSUE103.plain){
   const {measureText,canvas}=measurerFor(layout,config,canvases,byKey);
   const before=canvas.requested().length;
   const pages=layout.paginateText(ISSUE103.source.text,
    {maxWidth:config.maxWidth,measureText,maxLines:config.maxLines});
   assert.deepEqual(pages,config.pages,config.id);
   const calls=canvas.requested().slice(before);
   assert.ok(calls.length<config.baselineNativeMeasureTextCalls,
    `${config.id}: ${calls.length} native measurements, baseline ${config.baselineNativeMeasureTextCalls}`);
   assert.equal(new Set(calls).size,calls.length,`${config.id}: duplicate native measurement within one pagination call`);
  }
 } finally { delete globalThis.document; }
});

test('issue103 mixed word boundaries keep baseline pages with letterSpacing',()=>{
 const canvases=installCanvas();
 const layout=freshLayout();
 try{
  const spec=ISSUE103.mixed;
  const measureText=layout.createTextMeasurer(spec.font,spec.letterSpacing);
  const canvas=canvases.at(-1);
  const pages=layout.paginateTimedWords(spec.text,spec.spans,
   {maxWidth:spec.maxWidth,measureText,maxLines:spec.maxLines});
  assert.deepEqual(pages,spec.pages);
  const calls=canvas.requested();
  assert.ok(calls.length<spec.baselineNativeMeasureTextCalls,
   `${calls.length} native measurements, baseline ${spec.baselineNativeMeasureTextCalls}`);
  assert.equal(new Set(calls).size,calls.length);
 } finally { delete globalThis.document; }
});

test('issue103 measurement reuse is scoped to one call and follows font metric changes',()=>{
 const canvases=installCanvas();
 const layout=freshLayout();
 try{
  const config=ISSUE103.timed.find(item=>item.id==='medium-140');
  const measureText=layout.createTextMeasurer(config.font,config.letterSpacing);
  const canvas=canvases.at(-1);
  const run=()=>{
   const before=canvas.requested().length;
   const pages=layout.paginateTimedWords(ISSUE103.source.text,ISSUE103.source.alignedWords,
    {maxWidth:config.maxWidth,measureText,maxLines:config.maxLines});
   return {pages,calls:canvas.requested().length-before};
  };
  const first=run();
  const second=run();
  assert.deepEqual(second.pages,first.pages);
  assert.equal(second.calls,first.calls);
  assert.ok(second.calls>0,'a later call must measure again instead of reading an older call\'s cache');
  // Same font, only spacing changes: a separate measurer must add the spacing
  // to measured widths and affect pagination weight without reusing widths
  // measured for the spacing-0 measurer. This check runs before font scale is
  // changed, so the font metric itself is held constant.
  const spacingZero=layout.createTextMeasurer(config.font,0);
  const canvasCount=canvases.length;
  const spacingTwo=layout.createTextMeasurer(config.font,2);
  assert.equal(canvases.length,canvasCount+1,'spacing-2 must use an independent measurer');
  assert.notEqual(spacingTwo,spacingZero);
  const spacingCanvas=canvases.at(-1);
  const sample='学生聚集聊天';
  const expectedSpacing=2*(Array.from(sample).length-1);
  assert.ok(Math.abs((spacingTwo(sample)-spacingZero(sample))-expectedSpacing)<1e-9,
   'only letterSpacing must change the sampled width');
  const spacingStart=spacingCanvas.requested().length;
  const spacedPages=layout.paginateTimedWords(ISSUE103.source.text,ISSUE103.source.alignedWords,
   {maxWidth:config.maxWidth,measureText:spacingTwo,maxLines:config.maxLines});
  assert.ok(spacingCanvas.requested().length-spacingStart>0,
   'spacing-2 measurer must perform native measurements, not reuse old widths');
  const totalWeight=pages=>pages.reduce((sum,page)=>sum+page.weight,0);
  assert.ok(totalWeight(spacedPages)>totalWeight(first.pages),
   'letterSpacing must increase pagination weight');
  assert.notDeepEqual(spacedPages.map(page=>page.weight),first.pages.map(page=>page.weight));
  // A font that finishes loading between calls changes widths without changing
  // the font string; the next call must observe the new metrics.
  canvas.setScale(3);
  const third=run();
  assert.ok(third.calls>0);
  assert.notDeepEqual(third.pages,first.pages);
  // A different font/spacing measurer must not reuse this one's widths.
  const large=ISSUE103.timed.find(item=>item.id==='large-64-spacing-2');
  const largeMeasure=layout.createTextMeasurer(large.font,large.letterSpacing);
  const largePages=layout.paginateTimedWords(ISSUE103.source.text,ISSUE103.source.alignedWords,
   {maxWidth:large.maxWidth,measureText:largeMeasure,maxLines:large.maxLines});
  assert.deepEqual(largePages,large.pages);
  assert.notEqual(largePages[0].weight,first.pages[0].weight);
 } finally { delete globalThis.document; }
});

test('issue103 one pagination call reuses the first width for the same text',()=>{
 const volatile=()=>{
  const counts=new Map();
  return value=>{
   const count=(counts.get(value)||0)+1;
   counts.set(value,count);
   return count===1?10:999;
  };
 };
 const timed=CaptionLayout.paginateTimedWords('ab',[{beg:0,end:1,rawStart:0,rawEnd:2}],
  {maxWidth:50,measureText:volatile(),maxLines:2});
 assert.deepEqual(timed.map(page=>page.text),['ab']);
 assert.equal(timed[0].weight,10);
 const plain=CaptionLayout.paginateText('ab',{maxWidth:50,measureText:volatile(),maxLines:2});
 assert.deepEqual(plain.map(page=>page.text),['ab']);
 assert.equal(plain[0].weight,10);
});
