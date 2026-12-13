import { shownJson, stepLabel, readableName } from '../presentation.ts';
type ResultStep = { status: string; output?: { value?: unknown }; error?: unknown; error_type?: string };

export default function SavedResult({ result }: { result: unknown }) {
  const data = (result as { data?: { steps?: Record<string, ResultStep>; status?: string } } | null)?.data;
  if (!data?.steps) return <pre>{shownJson(result)}</pre>;
  return <section aria-label="Результат вычислений">
    {data.status && <p>Состояние вычислений, <strong>{data.status}</strong></p>}
    <table className="result-table"><thead><tr><th>Шаг</th><th>Состояние</th><th>Результат или диагностика</th></tr></thead>
      <tbody>{Object.entries(data.steps).map(([id, row]) => <tr key={id}><td>{stepLabel(id)}</td><td>{row.status}</td>
        <td>{row.error != null ? <><small>{row.error_type}</small><pre>{typeof row.error === 'string' ? readableName(row.error,'Сбой шага') : shownJson(row.error)}</pre></>
          : <pre>{shownJson(row.output?.value ?? row.output ?? null)}</pre>}</td></tr>)}</tbody></table>
  </section>;
}
