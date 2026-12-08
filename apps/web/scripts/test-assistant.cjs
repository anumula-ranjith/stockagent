const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),ts=require('typescript'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'../src/app/api/assistant/route.ts');
const compiled=ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
const loaded=new Module(filename);loaded.paths=module.paths;
let authenticated=true, captured;
class NextRequest extends Request {get nextUrl(){return new URL(this.url)}}
loaded.require=name=>name==='next/server'?{NextRequest}:name==='@/lib/proxy'?{proxy:async()=>new Response(null,{status:authenticated?200:401})}:require(name);
loaded._compile(compiled,filename);
function request(body,origin='http://localhost:3001') {return new NextRequest('http://localhost:3001/api/assistant',{method:'POST',headers:{host:'localhost:3001',origin,'x-stock-agents-request':'1','content-type':'application/json'},body:JSON.stringify(body)})}
(async()=>{
 const body={messages:[{role:'user',content:'How is QUANTORA updated?'}]};
 assert.equal((await loaded.exports.POST(request(body,'https://other.example'))).status,403);
 authenticated=false;assert.equal((await loaded.exports.POST(request(body))).status,401);authenticated=true;
 delete process.env.OPENAI_API_KEY;assert.equal((await loaded.exports.POST(request(body))).status,503);
 process.env.OPENAI_API_KEY='test-only-not-a-real-key';
 assert.equal((await loaded.exports.POST(request({messages:[]}))).status,400);
 global.fetch=async(url,init)=>{captured=JSON.parse(init.body);return Response.json({output:[{content:[{type:'output_text',text:'Test product explanation'}]}]})};
 const response=await loaded.exports.POST(request(body));assert.equal(response.status,200);assert.equal((await response.json()).answer,'Test product explanation');
 for(const fact of ['FinBERT','NSE bhavcopy','07:00','18:30','no typed EMA/AND/OR','immutable published release','no direct access'])assert.ok(captured.instructions.includes(fact),fact);
 assert.equal(captured.store,false);
 global.fetch=async()=>new Response(null,{status:429});assert.equal((await loaded.exports.POST(request(body))).status,502);
 console.log('Assistant request validation, authentication, provider failure and updated context tests passed.');
})().catch(error=>{console.error(error);process.exitCode=1});
