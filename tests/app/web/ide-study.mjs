import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { distinctTitles } from '../../../src/app/ide_extension/presentation.cjs';

// Read the same pages as the editor to distinguish runs with identical names.
// Only the two human-readable selections are sent to the quick picker.
export async function chooseDurations(page, api, wsPath, results, mark) {
  const widget = page.locator('.quick-input-widget');
  const input = widget.locator('.input');
  async function pick(prompt, label) {
    const filter = widget.getByPlaceholder(prompt, { exact: true });
    await filter.waitFor();
    const option = widget.getByRole('option').getByText(label, { exact: true });
    if (!await option.count()) await filter.fill(label);
    await option.click();
  }
  const runsPrompt = 'Добавьте результат или запустите анализ';
  async function select(alias, job) {
    const ref = results[alias];
    const prompt = job ? 'Шаг расчёта или вариант L1' : runsPrompt;
    let offset = 0;
    for (;;) {
      const params = { offset, limit: 20 };
      if (job) params.job_id = ref.job_id;
      const choices = await (await api.get(wsPath + '/script-inputs', { params })).json();
      const rows = job ? choices.outputs : [...choices.manual_schedules, ...choices.runs];
      const item = distinctTitles(rows, job ? 'Результат' : 'Расчёт').find(row => job ?
        row.step === (ref.step ?? null) && row.variant === (ref.variant ?? null) :
        row.job_id === ref.job_id && row.revision === ref.revision);
      if (item) return pick(prompt, item.title);
      if (choices.next_offset == null) {
        throw new Error(alias + ' — ' + prompt + '. Доступны ' + rows.map(row => row.title).join(', '));
      }
      await pick(prompt, job ? 'Другие результаты' : 'Другие расчёты');
      offset = choices.next_offset;
    }
  }
  await pick('Файл анализа из проекта', 'durations.py');
  for (const alias of ['опыт1', 'опыт2']) {
    await select(alias, false);
    await select(alias, true);
    await widget.getByText('Имя входа для read_result в Python').waitFor();
    await input.fill(alias);
    await page.keyboard.press('Enter');
    await mark(alias + '_ms');
  }
  await widget.getByText('опыт1, опыт2', { exact: true }).waitFor();
  await pick(runsPrompt, 'Запустить анализ');
}

// Keep the checked-in tutorial as the source, including edits made between runs.
export async function studyFiles(study, api, projectPath, headers, previous) {
  const compare = study === 'durations';
  const entrypoint = compare ? 'durations.py' : 'study.py';
  const outputs = { report: { path: 'report.json', media_type: 'application/json',
    max_bytes: 1024 ** 2, json_schema: { type: 'object' } } };
  const config = { files: [entrypoint], entrypoint, argv: [], inputs: {}, outputs,
    environment: {}, network: 'none', seed: 42, disk_bytes: 64 * 1024 ** 2, log_bytes: 65536 };
  const run = { environment: { id: 'docker-local', revision: Number(process.env.APS_TEST_SCRIPT_REVISION ?? 1) },
    budget: { cpu_count: 1, rss_bytes: 805306368, wall_time_s: 55, cpu_time_s: 48,
      simulator_calls: 100, cancel_grace_s: 2 } };
  let source;
  function edit(before, after) {
    assert.equal(source.split(before).length, 2, 'Expected one occurrence of ' + before);
    source = source.replace(before, after);
  }
  if (compare) {
    const guide = await readFile('docs/app/guide/code.md', 'utf8');
    source = guide.split('## Сравнить результаты расчётов')[1].split('```python\n')[1].split('```')[0];
    assert.notEqual(previous.results.опыт1.job_id, previous.results.опыт2.job_id);
    return { [entrypoint]: source, 'run.json': JSON.stringify(run, null, 2) };
  } else {
    source = await readFile('tutorials/optimization/09_antenna_study.py', 'utf8');
    outputs.chart = { path: 'study.png', media_type: 'image/png', max_bytes: 1024 ** 2, json_schema: null };
    config.argv = ['--algorithm', ['noise', 'all'].includes(study) ? 'all' : 'series'];
    if (study === 'noise') {
      edit('catalog=CATALOG, bandwidth_hz=1e6):', 'catalog=CATALOG, bandwidth_hz=1e6, npol=1):');
      edit('polarizations=1', 'polarizations=npol');
      edit("METRIC = 'settle'", "METRIC = 'noise'");
      edit("direction='max', unit='s'", "direction='min', unit='mJy'");
      edit("return {metric: (row[metric + '_s'], 's')}", "return {metric: (row['noise_jy'], 'Jy')}");
      edit('point.objectives[metric] > best.objectives[metric]', 'point.objectives[metric] < best.objectives[metric]');
      const filename = 'приёмник.json';
      const data = Buffer.from(JSON.stringify([
        { settle_s: 2, duration_s: 25, sefd_jy: 1000, npol: 1 },
        { settle_s: 0.5, duration_s: 20, sefd_jy: 1000, npol: 2 },
      ]));
      const upload = await api.post(projectPath + '/inputs', {
        headers, params: { filename, size_bytes: data.length }, data });
      if (!upload.ok()) throw new Error(await upload.text());
      config.inputs[filename] = { filename, sha256: (await upload.json()).sha256 };
      config.argv.push('--cases', filename);
    } else if (study === 'replay') {
      config.results = { опыт1: { job_id: previous.job_id, revision: previous.revision, step: 'report' } };
      config.argv = ['--from-result', 'опыт1', '--metric', 'margin'];
    } else if (study === 'cancel') {
      edit('    main()\n', '    import time\n    time.sleep(10)\n    main()\n');
    }
  }
  return { [entrypoint]: source, 'script.json': JSON.stringify(config, null, 2), 'run.json': JSON.stringify(run, null, 2) };
}
