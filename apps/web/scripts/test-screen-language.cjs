const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const Module = require('node:module');
const ts = require('typescript');

function load(name, dependencies = {}) {
  const filename = path.resolve(__dirname, '../src/lib', name + '.ts');
  const compiled = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
  }).outputText;
  const loaded = new Module(filename);
  loaded.paths = module.paths;
  const fallback = loaded.require.bind(loaded);
  loaded.require = name => dependencies[name] || fallback(name);
  loaded._compile(compiled, filename);
  return loaded.exports;
}

const filters = load('screen-filters');
const {compileScreenQuery: query} = load('screen-language', {'./screen-filters': filters});


assert.equal(query('ema9>ema21 in nifty500 show that tickers i need only crossed that today').filters.ema_rule, 'cross_up');
assert.equal(query('Nifty500 EMA(9) crossed above EMA(21) today.').filters.session_scope, 'today');
assert.equal(query('EMA9 > EMA21 in Nifty500').filters.ema_rule, 'above');
assert.equal(query('Nifty50 EMA9 crossed below EMA21 today').filters.ema_rule, 'cross_down');
assert.equal(query('Nifty500 EMA9 > EMA21 and RSI >= 60 and volume_ratio >= 1.5').filters.technical_rules[1].value, 1.5);
assert.equal(query('SP500 EMA9 crossed above EMA21 today', true).filters.index_code, 'SP500');
assert.equal(filters.defaultScreen.ema_rule, 'any');
for (const text of ['EMA9 > EMA21 or RSI >= 60', 'EMA21 > EMA9', 'EMA9 > EMA21 yesterday',
  'EMA9 > EMA21; DROP TABLE stocks', 'EMA0 > EMA21', 'SP500 EMA9 > EMA21']) {
  assert.throws(() => query(text));
}
const compiled = query('Nifty500 EMA9 crossed above EMA21 today').filters;
assert.deepEqual(filters.parseScreen(JSON.stringify(compiled)), compiled);
assert.equal(filters.screenRequest(compiled).session_scope, 'today');
assert.equal(filters.screenRequest(compiled).ema_sessions_ago, 0);
console.log('Query compiler, validation, filter isolation, persistence and request mapping passed.');
