const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),ts=require('typescript'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'../src/lib/api.ts');
const m=new Module(filename);m.paths=module.paths;
m._compile(ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
global.window={};let release='market_'+'a'.repeat(32),metadata=0,mismatch=false;const requests=[];
global.fetch=async(url,init)=>{
 if(url.endsWith('/market-release')){metadata++;return Response.json({enabled:true,release:{schema_name:release}})}
 const pinned=init.headers.get('X-Market-Release');requests.push([url,pinned]);
 return Response.json({ok:true},{headers:pinned?{'X-Market-Release':mismatch?'wrong':pinned}:{}});
};
(async()=>{
 await Promise.all([m.exports.api('/universe'),m.exports.api('/prices/TEST')]);assert.equal(metadata,1);
 release='market_'+'b'.repeat(32);await m.exports.api('/company-news');assert.equal(requests.at(-1)[1],'market_'+'a'.repeat(32));
 await m.exports.api('/admin/overview');assert.equal(requests.at(-1)[1],null);
 mismatch=true;await assert.rejects(()=>m.exports.api('/universe'),/does not match/);
 console.log('Concurrent request pinning, cross-tab consistency, control-plane isolation and mismatched-response rejection passed.');
})().catch(e=>{console.error(e);process.exitCode=1});
