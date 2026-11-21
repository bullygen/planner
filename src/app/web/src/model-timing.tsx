export type ModelTiming = { elapsed_s: number; prompt_eval_count: number | null; eval_count: number | null;
  load_duration?: number | null; prompt_eval_duration?: number | null; eval_duration?: number | null };

export default function ModelTimingRow({ call, index }: { call: ModelTiming; index: number }) {
  const seconds = (ns?: number | null) => ns == null ? 'неизвестно' : (ns / 1e9).toFixed(2) + ' с';
  return <div><p>Ответ {index + 1} · {call.elapsed_s.toFixed(2)} с · токены входа {call.prompt_eval_count ?? 'неизвестно'},
    выхода {call.eval_count ?? 'неизвестно'}</p>
    <small>Загрузка {seconds(call.load_duration)} · обработка входа {seconds(call.prompt_eval_duration)} · генерация {seconds(call.eval_duration)}
      {call.eval_duration != null && call.eval_duration > 0 && call.eval_count != null
        ? ' · ' + (call.eval_count * 1e9 / call.eval_duration).toFixed(1) + ' токенов/с' : ''}</small></div>;
}
