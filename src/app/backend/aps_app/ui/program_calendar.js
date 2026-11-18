/* Календарь исходной программы. Сохранение использует обычный MSB configure. */
'use strict';
var ProgramCalendar = (() => {
  const format = 'experiment-system-1.0';
  const clone = value => JSON.parse(JSON.stringify(value));
  const isProgram = value => value?.type === 'DataProduct' && value.format_id === format;
  const requests = value => [...(value?.data?.observations || []), ...(value?.data?.transfers || [])];
  const seconds = value => Number(value.toPrecision(15));
  function revise(value, id, {start, duration}) {
    const result = clone(value), row = requests(result).find(item => item.id === id);
    if (!row) throw Error('Задание отсутствует в программе.');
    if (duration !== undefined) row.duration_s = duration;
    if (!(Number.isFinite(row.duration_s) && row.duration_s > 0)) throw Error('Укажите положительную длительность.');
    if (start === null) delete row.start_s;
    else if (start !== undefined) row.start_s = start;
    const begin = row.start_s ?? row.window_s[0];
    if (!Number.isFinite(begin) || begin < row.window_s[0] || begin + row.duration_s > row.window_s[1]) {
      throw Error('Начало и длительность должны помещаться в допустимое окно. Его можно изменить в свойствах программы.');
    }
    return result;
  }
  function shift(row, delta, resize, quantum) {
    const first = Math.ceil(row.window_s[0]/quantum)*quantum;
    const start = row.start_s ?? first;
    if (resize) {
      const longest = Math.floor((row.window_s[1]-start)/quantum)*quantum;
      if (longest < quantum) throw Error('В допустимом окне нет целого шага модели.');
      return {start, duration:seconds(Math.max(quantum,Math.min(longest,Math.round((row.duration_s+delta)/quantum)*quantum)))};
    }
    const last = Math.floor((row.window_s[1]-row.duration_s)/quantum)*quantum;
    if (last < first) throw Error('Для этой длительности в окне нет начала на сетке модели.');
    return {start:seconds(Math.max(first,Math.min(last,Math.round((start+delta)/quantum)*quantum))),duration:row.duration_s};
  }
  function sourceName(value) {
    const schedule = value?.type === 'ScheduleCandidate' ? value : value?.schedule;
    return (value?.provenance?.system_program || schedule?.scenario?.provenance?.system_program)?.system_name || null;
  }
  function attach({host, context, canWrite, persist, saved, properties, openSource, calculate}) {
    let base = null, draft = null, identity = null, selected = null, dirty = false, busy = false;
    let origin = null, quantum = 1, error = '', view = null, generation = 0, offset = 0;
    const el = (tag, text, className) => {
      const value = document.createElement(tag);
      if (text !== undefined) value.textContent = text;
      if (className) value.className = className;
      return value;
    };
    const action = (text, fn, disabled = false) => {
      const button = el('button', text); button.type = 'button'; button.disabled = disabled;
      button.addEventListener('click', async () => {try {await fn();} catch (failure) {error = failure.message; draw();}});
      return button;
    };
    const writable = () => canWrite() && !busy;
    const update = (id, patch) => {
      if (!writable()) return;
      draft = revise(draft, id, patch); selected = id; dirty = JSON.stringify(draft.data) !== JSON.stringify(base.data);
      error = ''; draw();
    };
    const utc = value => new Date(Date.parse(draft.data.epoch_utc) + value * 1000).toISOString().replace('T', ' ').replace('.000Z', ' UTC');
    const names = row => {
      const components = Object.fromEntries((draft.data.components || []).map(item => [item.id, item.title]));
      return row.target_id ? components[row.target_id] || row.target_id : 'Передача: ' + row.connection_id;
    };
    function input(label, value, change, step = quantum) {
      const wrapper = el('label', label), field = el('input'); field.type = 'number'; field.step = String(step);
      field.value = value; field.disabled = !writable(); field.setAttribute('aria-label', label);
      field.addEventListener('change', () => {try {change(field.value === '' ? NaN : Number(field.value));} catch (failure) {error = failure.message; draw();}});
      wrapper.append(field); return wrapper;
    }
    function draw() {
      if (!draft) return;
      host.replaceChildren(); host.hidden = false;
      const header = el('div', undefined, 'panel-title'), heading = el('div');
      heading.append(el('h2', 'Программа в календаре'), el('p', base.name, 'muted'));
      const controls = el('div', undefined, 'button-row');
      const commit=action(busy ? 'Сохранение…' : 'Сохранить новую версию', save, !writable() || !dirty);
      const run=action('Рассчитать опыт',() => {if(writable() && !dirty) return calculate?.(base.name);},!writable() || dirty || !calculate);
      (dirty ? commit : run).className='primary';
      controls.append(commit,run,
        action('Отменить правки', () => {draft = clone(base); dirty = false; error = ''; draw();}, !writable() || !dirty),
        action('Свойства программы', () => properties(base.name), busy || dirty));
      header.append(heading, controls); host.append(header);
      host.append(el('p', 'Это заданная программа, не подтверждённое исполнение. Полоса — допустимое окно; блок — выбранное начало и длительность. Пунктир: начало выбирает планировщик.', 'muted'));
      const status = el('p', error || (dirty ? 'Есть несохранённые изменения. После сохранения выполните расчёт новой версии.' : 'Программа сохранена. Физические условия проверяются при расчёте.'), error ? 'error' : 'muted');
      status.setAttribute('role', error ? 'alert' : 'status'); host.append(status);
      const zoom = el('div', undefined, 'button-row');
      const range = (begin, end) => {if (!Number.isFinite(begin) || !Number.isFinite(end) || begin < 0 || end <= begin || end > draft.data.horizon_s) throw Error('Границы просмотра должны лежать внутри горизонта.'); view = [begin,end]; draw();};
      // Просмотр доступен и читателю; права относятся только к изменению программы.
      for (const [label,index] of [['Показать от, с',0],['До, с',1]]) {
        const wrapper = input(label, view[index], value => range(index ? view[0] : value, index ? value : view[1]), 'any');
        wrapper.lastChild.disabled = false; zoom.append(wrapper);
      }
      zoom.append(action('Весь горизонт', () => {view = [0,draft.data.horizon_s]; draw();})); host.append(zoom);
      host.append(el('p', utc(view[0]) + ' — ' + utc(view[1]) + ' · шаг перемещения ' + quantum + ' с', 'small muted'));
      const timeline = el('div', undefined, 'program-timeline');
      const span = view[1] - view[0], percent = t => Math.max(0,Math.min(100,(t-view[0])/span*100));
      const rows = requests(draft);
      if (!rows.length) timeline.append(el('p', 'Добавьте наблюдения или передачи в свойствах программы.'));
      if (rows.length > 100) {
        const pages = el('div',undefined,'button-row');
        pages.append(el('span',`Задания ${offset+1}–${Math.min(offset+100,rows.length)} из ${rows.length}`),
          action('Предыдущие',() => {offset-=100; draw();},offset===0),
          action('Следующие',() => {offset+=100; draw();},offset+100>=rows.length)); host.append(pages);
      }
      for (const row of rows.slice(offset,offset+100)) {
        const lane = el('div', undefined, 'program-lane'), label = action(row.id + ' · ' + names(row), () => {selected = row.id; draw();});
        label.className = 'program-label'; label.setAttribute('aria-pressed', String(selected === row.id));
        const track = el('div', undefined, 'program-track'), window = el('div', undefined, 'program-window');
        window.style.left = percent(row.window_s[0]) + '%'; window.style.width = (percent(row.window_s[1])-percent(row.window_s[0])) + '%';
        track.append(window);
        const start = row.start_s ?? row.window_s[0], duration = row.duration_s;
        if (Number.isFinite(duration) && start < view[1] && start+duration > view[0]) {
          const block = el('button', undefined, 'program-event' + (row.start_s === undefined ? ' automatic' : ''));
          block.type = 'button'; block.disabled = !writable();
          block.setAttribute('aria-label', row.id + ': ' + start + ' с, длительность ' + duration + ' с');
          block.title = 'Перетащите блок для сдвига, правый край для длительности. Стрелки: сдвиг; Shift+стрелки: длительность.';
          const position = (begin, length) => {block.style.left = percent(begin) + '%'; block.style.width = Math.max(0,percent(begin+length)-percent(begin)) + '%';};
          position(start,duration); block.append(el('span', row.id), el('span', '↔', 'program-resize'));
          block.addEventListener('click', () => {selected = row.id; draw();});
          block.addEventListener('keydown', event => {
            if (!['ArrowLeft','ArrowRight'].includes(event.key) || !writable()) return;
            event.preventDefault();
            try {update(row.id,shift(row,event.key === 'ArrowLeft' ? -quantum : quantum,event.shiftKey,quantum));}
            catch (failure) {error=failure.message;draw();}
            host.querySelector(`[data-request-index="${rows.indexOf(row)}"]`)?.focus();
          });
          block.dataset.requestIndex = String(rows.indexOf(row));
          block.addEventListener('pointerdown', event => {
            if (!writable() || event.button !== 0) return;
            const width = track.getBoundingClientRect().width; if (!width) return;
            const first = event.clientX, resize = event.target.classList.contains('program-resize');
            let changed = null; block.setPointerCapture(event.pointerId);
            const move = next => {try {changed = shift(row,(next.clientX-first)/width*span,resize,quantum); position(changed.start,changed.duration);} catch (failure) {error=failure.message;changed=null;}};
            const finish = next => {
              block.removeEventListener('pointermove', move); block.removeEventListener('pointerup',finish); block.removeEventListener('pointercancel',cancel);
              if (block.hasPointerCapture?.(event.pointerId)) block.releasePointerCapture(event.pointerId);
              if (changed && next.type !== 'pointercancel') {try {update(row.id,changed);} catch (failure) {error = failure.message; draw();}}
              else draw();
            };
            const cancel = next => finish(next);
            block.addEventListener('pointermove', move); block.addEventListener('pointerup',finish); block.addEventListener('pointercancel',cancel);
          });
          track.append(block);
        }
        const detail = Number.isFinite(duration) ? `${row.start_s === undefined ? 'Начало выбирает L2; ' : 'Начало '+row.start_s+' с; '}длительность ${duration} с` : 'Длительность не задана';
        lane.append(label,track,el('small',detail)); timeline.append(lane);
      }
      host.append(timeline);
      const row = rows.find(item => item.id === selected);
      if (row) {
        const fields = el('div', undefined, 'program-time-fields'); fields.append(el('h3',row.id + ' · ' + names(row)));
        fields.append(el('p',`Допустимое окно: ${row.window_s[0]} — ${row.window_s[1]} с. Остальные условия сохраняются.`));
        const group = el('div', undefined, 'button-row');
        group.append(input('Начало, с',row.start_s ?? row.window_s[0], start => update(row.id,{start})),
          input('Длительность, с',row.duration_s ?? '', duration => update(row.id,{duration})),
          action('Выбирать начало планировщику', () => update(row.id,{start:null}), !writable() || row.start_s === undefined));
        fields.append(group); host.append(fields);
      }
    }
    async function save() {
      if (!writable() || !dirty) return;
      const ticket = generation, entry = {...origin}, entity = clone(draft);
      if (entity.provenance) delete entity.provenance.program_revision;
      const existing = context().project?.items || {};
      let index = 1; while (existing[`${base.name}-calendar-${index}`]) index++;
      entity.name = `${base.name}-calendar-${index}`;
      busy = true; error = ''; draw();
      try {
        const result = await persist(entity,entry);
        if (ticket !== generation) return;
        dirty = false; await saved(result,entry);
      } catch (failure) {if (ticket === generation) error = failure.message;}
      finally {if (ticket === generation) {busy = false; draw();}}
    }
    return {
      dirty: () => dirty,
      select(id) {
        if (!draft) return;
        const index = requests(draft).findIndex(row => row.id === id);
        if (index < 0) return;
        selected = id; offset = Math.floor(index/100)*100; draw();
      },
      load(value) {
        const ctx = context(), key = ctx.projectId + ':' + value?.name;
        if (isProgram(value) && value.data?.observations && value.data?.transfers) {
          if (key === identity && dirty && !busy && origin.fingerprint !== ctx.fingerprint) {
            if (JSON.stringify(value.data) === JSON.stringify(base.data)) {
              origin.fingerprint = ctx.fingerprint;
              error = '';
            } else error = 'Исходная программа изменилась. Отмените правки и повторно откройте её.';
          }
          if (key !== identity || !dirty && !busy) {
            const same = key === identity;
            generation++; identity = key; base = clone(value); draft = clone(value); dirty = false; busy = false; error = '';
            origin = {projectId:ctx.projectId, fingerprint:ctx.fingerprint, sourceName:value.name};
            view = same && view && view[1] <= value.data.horizon_s ? view : [0,value.data.horizon_s];
            offset = same ? Math.min(offset, Math.max(0,Math.ceil(requests(value).length/100)-1)*100) : 0;
            selected = requests(value).find(row => row.id === selected)?.id || requests(value)[0]?.id;
            const steps = [...new Set((value.data.model_bindings || []).map(binding => ctx.project?.items?.[binding.input_ref]?.scenario?.time_quantum_s).filter(step => Number.isFinite(step) && step > 0))];
            quantum = steps.length === 1 ? steps[0] : 1;
          }
          draw(); return true;
        }
        generation++; identity = key; base = draft = null; dirty = busy = false; host.replaceChildren();
        const source = sourceName(value); host.hidden = !source;
        if (source) {
          host.append(el('p','Время и длительность этого опыта задаются общей программой. Сохранённый результат останется прежним.'));
          host.append(action('Открыть программу в календаре', () => openSource(source), !ctx.project?.items?.[source]));
        }
        return false;
      },
    };
  }
  return {isProgram, requests, revise, shift, sourceName, attach};
})();
