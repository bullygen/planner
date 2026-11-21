// Intl handles the browser's time zone and daylight-saving transitions. A JS
// Date cannot represent :60. Use the preceding second for its local date and
// UTC offset, then render the second recorded by planner.
export function calendarClock(span: number, timeZone?: string) {
  const options: Intl.DateTimeFormatOptions = {
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone,
    ...(span < 180 ? {second: '2-digit'} : {}),
    ...(span < 5 ? {fractionalSecondDigits: span < .2 ? 3 : span < 2 ? 2 : 1} : {}),
    ...(span >= 86400 ? {day: '2-digit', month: '2-digit'} : {}),
    ...(timeZone !== 'UTC' ? {timeZoneName: 'shortOffset'} : {}),
  };
  const clock = new Intl.DateTimeFormat('ru-RU', options);
  const leapClock = new Intl.DateTimeFormat('ru-RU', {...options, second: '2-digit'});
  return (utc: string) => {
    const leap = utc.slice(17, 19) === '60';
    const instant = Date.parse(leap ? utc.slice(0, 17) + '59' + utc.slice(19) : utc);
    if (!Number.isFinite(instant)) return utc;
    if (!leap) return clock.format(instant);
    return leapClock.formatToParts(instant).map(part => part.type === 'second' ? '60' : part.value).join('');
  };
}
