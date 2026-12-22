/* 网关模型清单的默认排序、区域筛选与排序方式。

   需求：模型表默认按「免费模型 → 普通模型 → Pro Only」分组，同类按消费倍率
   升序、同倍率按名称；并提供区域筛选（全部 / 国际版 / 国内版）与排序方式
   切换（默认排序 / 按名称 / 按消费倍率）。

   Run with Node.
*/
const assert = require('assert');
const {dashboardScript} = require('./_dashboard_source.js');

const script = dashboardScript();

// One shared fake DOM for every dashboard suite: tests/_dom_stub.js.
const dom = require('./_dom_stub.js');
const tbody = dom.makeElement('tbody');
dom.installDom({
  querySelector: {'#modelsTable tbody': tbody},
  fetch: () => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve({data: [], catalog: null}),
    text: () => Promise.resolve('{}'),
  }),
});

const api = new Function(script + `
  ; return { renderAvailableModels, setModelRealmFilter, setModelSortMode,
             modelDisplayList, SORT_STATE };`)();

let checks = 0;
const check = (label, cond, extra) => {
  checks += 1;
  assert.ok(cond, label + (extra ? '  [' + extra + ']' : ''));
};

function render(models){
  tbody.innerHTML = '';
  global.MODELS_DATA = models;
  window.MODELS_DATA = models;
  api.renderAvailableModels();
  return tbody.innerHTML;
}

const rowIds = html => {
  const out = [];
  for(const row of html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)){
    const m = row[1].match(/data-label="模型 ID"[^>]*>[\s\S]*?<b>([^<]+)<\/b>/);
    if(m) out.push(m[1]);
  }
  return out;
};

// 一组覆盖三类（免费 / 普通 / Pro Only）、同倍率不同名、无倍率的模型。
const MODELS = [
  { id: 'pro-b', name: 'Pro B', credits: 'x2.00', entitlement: {source: 'catalog', required: 'standard', at: 1}, realms: ['intl'] },
  { id: 'normal-2', name: '普通B', credits: 'x0.79', realms: ['intl', 'cn'] },
  { id: 'free-2', name: '免费B', credits: 'x0.00', realms: ['intl'] },
  { id: 'pro-a', name: 'Pro A', credits: 'x2.00', entitlement: {source: 'catalog', required: 'standard', at: 1}, realms: ['intl'] },
  { id: 'normal-1', name: '普通A', credits: 'x0.29', realms: ['cn'] },
  { id: 'free-1', name: '免费A', credits: 'x0.00', realms: ['intl', 'cn'] },
  { id: 'no-rate', name: '无倍率', credits: '', realms: ['intl'] },
];

// 1. 默认排序：免费 → 普通 → Pro Only；同类按倍率升序；同倍率按名称。
let html = render(MODELS);
check('default order groups free, normal, then pro only',
      rowIds(html).join(',') === 'free-1,free-2,normal-1,normal-2,no-rate,pro-a,pro-b',
      rowIds(html).join(','));
check('free models come before paid ones', rowIds(html)[0].startsWith('free'));
check('pro only models sink to the bottom', rowIds(html).slice(-2).join(',') === 'pro-a,pro-b');

// 2. 区域筛选：all 显示全部；intl 只留 realms 含 intl；cn 只留 realms 含 cn。
api.setModelRealmFilter('intl');
check('intl filter keeps only models listed in intl',
      rowIds(tbody.innerHTML).join(',') === 'free-1,free-2,normal-2,no-rate,pro-a,pro-b',
      rowIds(tbody.innerHTML).join(','));
api.setModelRealmFilter('cn');
check('cn filter keeps only models listed in cn',
      rowIds(tbody.innerHTML).join(',') === 'free-1,normal-1,normal-2',
      rowIds(tbody.innerHTML).join(','));
api.setModelRealmFilter('all');
check('all filter restores every row', rowIds(tbody.innerHTML).length === MODELS.length);

// 3. 缺失 realms 时回落到独占规则表（旧服务端兼容）。
html = render([{ id: 'gpt-6-astra', credits: 'x6.67', realms: [] },
               { id: 'deepseek-v4-pro', credits: 'x0.51' },
               { id: 'deepseek-v4.1-flash', credits: 'x0.00' }]);
api.setModelRealmFilter('intl');
check('missing realms fall back to the exclusive table for intl',
      rowIds(tbody.innerHTML).includes('gpt-6-astra') &&
      rowIds(tbody.innerHTML).includes('deepseek-v4.1-flash') &&
      !rowIds(tbody.innerHTML).includes('deepseek-v4-pro'),
      rowIds(tbody.innerHTML).join(','));
api.setModelRealmFilter('cn');
check('missing realms fall back to the exclusive table for cn',
      rowIds(tbody.innerHTML).includes('deepseek-v4-pro') &&
      !rowIds(tbody.innerHTML).includes('gpt-6-astra'),
      rowIds(tbody.innerHTML).join(','));
api.setModelRealmFilter('all');

// 4. 筛选后没有命中时显示专门的空态，而不是「暂无可用模型」。
html = render([{ id: 'only-intl', name: 'Only Intl', credits: 'x0.00', realms: ['intl'] }]);
api.setModelRealmFilter('cn');
check('empty filter result says so', tbody.innerHTML.includes('当前筛选下暂无模型'), tbody.innerHTML);
api.setModelRealmFilter('all');

// 5. 排序方式：按名称。
api.setModelSortMode('name');
html = render(MODELS);
const names = rowIds(html);
check('name sort orders by name (numeric aware)',
      names.indexOf('free-1') < names.indexOf('free-2') &&
      names.indexOf('pro-a') < names.indexOf('pro-b'),
      names.join(','));

// 6. 排序方式：按消费倍率（免费与 Pro Only 不分组，无倍率排最后）。
api.setModelSortMode('rate');
html = render(MODELS);
const rates = rowIds(html);
check('rate sort puts free first and no-rate last',
      rates[0].startsWith('free') && rates[rates.length - 1] === 'no-rate',
      rates.join(','));
check('rate sort orders by numeric rate',
      rates.indexOf('normal-1') < rates.indexOf('normal-2'),
      rates.join(','));

// 7. 切换排序方式会清掉表头点击排序，避免两套排序互相覆盖。
api.SORT_STATE.modelsTable = {col: 0, dir: 'desc'};
api.setModelSortMode('default');
check('switching sort mode clears the header sort state',
      !api.SORT_STATE.modelsTable,
      JSON.stringify(api.SORT_STATE));

console.log('model table sort assertions passed (' + checks + ' checks)');
