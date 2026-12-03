# Каталог сообщений SOAP

Это исполняемый каталог коннектора: строки таблицы загружаются
`issues.py`, поэтому номер, фактический шаблон и русское описание должны
оставаться согласованными. Дефектные ANSI-последовательности очищаются до
классификации; незнакомые будущие коды сохраняются как fatal issues.

| Номер ошибки | Текст вывода | Описание ошибки естественным языком |
|---|---|---|
| 01 | `#01 No json file found with name: <filename>` | Не удалось открыть входной JSON-файл. |
| 01 | `#01 Error while reading JSON file: + <parser text>` | JSON-файл открыт, но его содержимое не удалось разобрать. |
| 02 | `#02 Unable to open file <filename>` | Не удалось открыть VTK-файл геометрии. |
| 03 | `#03 Can't open EOP file with filename: <filename>` | Не удалось открыть файл Earth Orientation Parameters. |
| 041 | `#041 No such EGM file <filename>` | Не удалось открыть файл коэффициентов гравитационного поля EGM. |
| 042 | `#042 No egmfilename given in the input file` | Для расчёта гравитации не задан EGM-файл. |
| 051 | `#051 No IGRF file given in the input file` | Не задан файл коэффициентов магнитного поля IGRF. |
| 052 | `#052 Incorrect IGRF filename: <filename>` | Указанный IGRF-файл не удалось открыть. |
| 061 | `#061 Thrusters data file not given in the input file` | Не задан файл активаций двигателей стабилизации. |
| 062 | `#062 Incorrect thrusters data filename: <filename>` | Файл активаций двигателей стабилизации не удалось открыть. |
| 071 | `#071 Magnets data file not given` | Не задан файл активаций магнеторкеров. |
| 072 | `#072 Incorrect magnetic toruqers data filename: <filename>` | Файл активаций магнеторкеров не удалось открыть. |
| 08 | `#08 No such orbit file <filename>` | Не удалось открыть внешний файл орбиты. |
| 09 | `#09 Can't open TLS file <filename>` | Не удалось загрузить CSPICE leap-seconds kernel. |
| 010 | `#010 Can't open ephemeris file <filename>` | Не удалось загрузить CSPICE ephemeris kernel. |
| 011 | `#011 Can't open gm file <filename>` | Не удалось загрузить CSPICE kernel с GM. |
| 012 | `#012 Can't create an output file with such path: <filename>` | Не удалось создать выходной файл эфемерид. |
| 013 | `#013 Can't create a telemetry file with such path: <filename>` | Не удалось создать файл телеметрии. |
| 014 | `#014 Can't create an outputinfo file with filename <filename>` | Не удалось создать файл output-info. |
| 1110_interval | `#1110_interval Interval not given` | В simulation отсутствует обязательный interval. |
| 1111_interval | `#1111_interval Invalid value of interval <value>` | Некорректное значение interval. |
| 1121_orbit_file | `#1121_orbit_file Invalid value of orbit filename <value>` | Поле orbit_file не удалось прочитать как имя файла. |
| 1131_output_step | `#1131_output_step Invalid value of output step <value>` | Некорректное значение output_step. |
| 1140_start_time | `#1140_start_time Start time not given` | Отсутствует обязательное start_time. |
| 1141_start_time | `#1141_start_time <Time exception>` | start_time имеет неверный формат или календарное значение. |
| 1150_step | `#1150_step Step not given` | Отсутствует обязательный integration step. |
| 1151_step | `#1151_step Invalid value of step <value>` | Некорректный integration step. |
| 1211_angular_velocity | `#1211_angular_velocity <array/type error>` | Некорректный трёхкомпонентный angular_velocity. |
| 1220_inertia_tensor | `#1220_inertia_tensor Inertia tensor not given` | Не задан обязательный inertia_tensor. |
| 1221_inertia_tensor | `#1221_inertia_tensor <array/type error>` | Некорректно задан диагональный inertia_tensor. |
| 1230_mass | `#1230_mass Mass not given` | Не задана обязательная масса аппарата. |
| 1231_mass | `#1231_mass Invalid value of mass <value>` | Масса аппарата имеет недопустимое значение. |
| 1240_quaternion | `#1240_quaternion Quaternion not given` | Не задан обязательный quaternion. |
| 1241_quaternion | `#1241_quaternion <array/type error>` | Quaternion должен содержать четыре числа. |
| 1250_state_vector | `#1250_state_vector State not given` | Не задан state_vector и одновременно не задан orbit_file. |
| 1251_state_vector | `#1251_state_vector <array/type error>` | State vector должен содержать шесть чисел. |
| SRP_UNAVAILABLE | `#SRP_UNAVAILABLE <field> requires SRP.` | Параметр требует внешней трассировки SRP. В этой сборке доступна полигональная модель давления света. |
| 1311_hdf5_file | `#1311_hdf5_file Invalid hdf5 filename <value>` | Некорректно задан путь к HDF5-геометрии. |
| 1320_polygons.count | `#1320_polygons.count Count not given` | В polygons не задан count. |
| 1321_polygons.count | `#1321_polygons.count Invalid value of polygons count <value>` | Некорректное количество полигонов. |
| 1321_polygons[i] | `#1321_polygons[<i>] <array/type error>` | Некорректны параметры конкретного полигона. |
| 1321_polygons.parameters | `#1321_polygons.parameters <array/count error>` | Массив polygon parameters не соответствует count. |
| 1330_solar_panels | `#1330_solar_panels Count not given` | В solar_panels не задан count. |
| 1331_solar_panels.count | `#1331_solar_panels.count Invalid value of solar_panels.count <value>` | Некорректное количество солнечных панелей. |
| 1331_solar_panel[i] | `#1331_solar_panel[<i>] <array/type error>` | Некорректны параметры конкретной солнечной панели. |
| 1331_solar_panels.parameters | `#1331_solar_panels.parameters <array/count error>` | Массив solar-panel parameters не соответствует count. |
| 1341_vkt_file | `#1341_vkt_file Invalid vtk_filename <value>` | Некорректный VTK filename; в коде ошибки сохранена опечатка vkt. |
| 1351_vtk_coeffs | `#1351_vtk_coeffs Invalid coefficients filename <value>` | Некорректный путь к файлу VTK-коэффициентов. |
| 1410_control_order.first | `#1410_control_order.first Not given first control system` | Не задана первая система управления. |
| 1411_control_order.first | `#1411_control_order.first Invalid value <value>` | Недопустимый код первой системы управления. |
| 1411_control_order.second | `#1411_control_order.second Invalid value <value>` | Недопустимый код второй системы управления. |
| 1420_correction_engines | `#1420_correction_engines Coutn not given` | Не задан count correction engines; опечатка Coutn присутствует в исходном выводе. |
| 1421_correction_engines.count | `#1421_correction_engines.count Invalid value <value> for count` | Некорректное число correction engines. |
| 1421_correction_engines[i] | `#1421_correction_engines[<i>] <array/type error>` | Некорректны параметры конкретного correction engine. |
| 1421_correction_engines.parameters | `#1421_correction_engines.parameters <array/count error>` | Массив correction engines не соответствует count. |
| 1430_gyrostats | `#1430_gyrostats Count not given` | Не задан count гиростатов. |
| 1431_gyrostats.count | `#1431_gyrostats.count Invalid value <value> for gyrostats count` | Некорректное количество гиростатов. |
| 1431_gyrostats | `#1431_gyrostats There must be 3*N gyrostats. Check 'Gyrostats vs Reaction Wheels' chapter` | Количество гиростатов не кратно трём. |
| 1431_gyrostats[i] | `#1431_gyrostats[<i>] <array/type error>` | Некорректны параметры конкретного гиростата. |
| 1431_gyrostats.parameters | `#1431_gyrostats.parameters <array/count error>` | Массив gyrostats parameters не соответствует count. |
| 1440_magnetorquers | `#1440_magnetorquers Count not given` | Не задан count магнеторкеров. |
| 1441_magnetorquers.count | `#1441_magnetorquers.count Invalid value <value> of magnetorquers count` | Некорректное число магнеторкеров. |
| 11_magnetorquers[i] | `#11_magnetorquers[<i>] <array/type error>` | Некорректны параметры магнеторкера; код не согласован со схемой #1441. |
| 1441_magnetorquers.parameters | `#1441_magnetorquers.parameters <array/count error>` | Массив magnetorquer parameters не соответствует count. |
| 1450_pulse_engines | `#1450_pulse_engines Count not given` | Не задан count импульсных двигателей. |
| 1451_pulse_engines.count | `#1451_pulse_engines.count Invalid value <value> for count` | Некорректное число импульсных двигателей. |
| 1451_pulse_engines[i] | `#1451_pulse_engines[<i>] <array/type error>` | Некорректны параметры импульсного двигателя. |
| 1451_pulse_engines.parameters | `#1451_pulse_engines.parameters <array/count error>` | Массив pulse-engine parameters не соответствует count. |
| 1460_reaction_wheels | `#1460_reaction_wheels Count not given` | Не задан count reaction wheels. |
| 1461_reaction_wheels.count | `#1461_reaction_wheels.count Invalid value <value> as count` | Некорректное число reaction wheels. |
| 1461_reaction_wheels | `#1461_reaction_wheels There must be exactly 4*N reaction wheels. Check 'Gyrostats vs Reaction Wheels' chapter` | Количество reaction wheels не кратно четырём. |
| 11_reaction_wheels[i] | `#11_reaction_wheels[<block>] <array/type error>` | Некорректны параметры 4-маховичного блока; код не согласован со схемой #1461. |
| 1461_reaction_wheels.parameters | `#1461_reaction_wheels.parameters <array/count error>` | Число parameter blocks reaction wheels некорректно. |
| 1510_orbital_control.corrections | `#1510_orbital_control.corrections Count not given` | Для orbital corrections не задан count. |
| 1511_orbital_control.corrections.count | `#1511_orbital_control.corrections.count Invalid value <value> for count'` | Некорректное число orbital corrections; лишняя кавычка есть в фактическом выводе. |
| 1510_orbital_control.corrections[i].start_time | `#1510_orbital_control.corrections[<i>].start_time No start_time` | У коррекции отсутствует start_time. |
| 1511_orbital_control.corrections[i].start_time | `#1511_orbital_control.corrections[<i>].start_time <Time exception>` | Некорректный start_time коррекции. |
| 1510_orbital_control.corrections[i].stop_time | `#1510_orbital_control.corrections[<i>].stop_time No stop time` | У коррекции отсутствует stop_time. |
| 1511_orbital_control.corrections[i].stop_time | `#1511_orbital_control.corrections[<i>].stop_time <Time exception>` | Некорректный stop_time коррекции. |
| 1511_orbital_control.corrections[i] | `#1511_orbital_control.corrections[<i>] <array/type error>` | Некорректен pulse/параметры конкретной orbital correction. |
| 1511_orbital_control.corrections.parameters | `#1511_orbital_control.corrections.parameters <array/count error>` | Массив corrections не соответствует count. |
| 1610_dump.count | `#1610_dump.count Count not given` | В dump не задан count. |
| 1611_dump.count | `#1611_dump.count Invalid value <value>` | Некорректный count dump-режимов. |
| 1610_dump[i] | `#1610_dump[<i>] No start_time` | У dump-режима отсутствует обязательное время начала. |
| 1610_dump[i] | `#1610_dump[<i>] No stop_time` | У dump-режима отсутствует обязательное время окончания. |
| 1611_dump[i].start_time | `#1611_dump[<i>].start_time <Time exception>` | Некорректный start_time dump. |
| 1611_dump[i].stop_time | `#1611_dump[<i>].stop_time <Time exception>` | Некорректный stop_time dump. |
| 1611_dump.parameters | `#1611_dump.parameters <array/count error>` | Массив dump parameters не соответствует count. |
| 1620_scan_motion.count | `#1620_scan_motion.count Count not given` | В scan_motion не задан count. |
| 1621_scan_motion.count | `#1621_scan_motion.count Invalid value <value> for count` | Некорректный count scan modes. |
| 1620_scan_motion[i] | `#1620_scan_motion[<i>] No start_time` | У scan-режима отсутствует обязательное время начала. |
| 1620_scan_motion[i] | `#1620_scan_motion[<i>] No stop_time` | У scan-режима отсутствует обязательное время окончания. |
| 1620_scan_motion[i].velocity | `#1620_scan_motion[<i>].velocity Velocity not given` | У scan mode не задан velocity. |
| 1621_scan_motion[i].start_time | `#1621_scan_motion[<i>].start_time <Time exception>` | Некорректный start_time scan. |
| 1621_scan_motion[i].stop_time | `#1621_scan_motion[<i>].stop_time <Time exception>` | Некорректный stop_time scan. |
| 1621_scan_motion[i].velocity | `#1621_scan_motion[<i>].velocity <array/type error>` | Некорректный трёхкомпонентный velocity scan. |
| 1621_scan_motion.parameters | `#1621_scan_motion.parameters <array/count error>` | Массив scan parameters не соответствует count. |
| 1630_slew_motion.count | `#1630_slew_motion.count Count not given` | В slew_motion не задан count. |
| 1631_slew_motion.count | `#1631_slew_motion.count Invalid value <value> for count` | Некорректный count slew modes. |
| 1630_slew_motion[i] | `#1630_slew_motion[<i>] No start_time` | У slew-режима отсутствует обязательное время начала. |
| 1630_slew_motion[i] | `#1630_slew_motion[<i>] No stop_time` | У slew-режима отсутствует обязательное время окончания. |
| 1630_slew_motion[i].quaternion | `#1630_slew_motion[<i>].quaternion Quaternion not given` | У slew mode не задан целевой quaternion. |
| 1631_slew_motion[i].start_time | `#1631_slew_motion[<i>].start_time <Time exception>` | Некорректный start_time slew. |
| 1631_slew_motion[i].stop_time | `#1631_slew_motion[<i>].stop_time <Time exception>` | Некорректный stop_time slew. |
| 1631_slew_motion[i].quaternion | `#1631_slew_motion[<i>].quaternion <array/type error>` | Некорректный quaternion slew. |
| 1631_slew_motion.parameters | `#1631_slew_motion.parameters <array/count error>` | Массив slew parameters не соответствует count. |
| 1640_stop_motion | `#1640_stop_motion Count not given` | В stop_motion не задан count. |
| 1641_stop_motion.count | `#1641_stop_motion.count Invalid value <value> for count` | Некорректный count stop modes. |
| 1640_stop_motion[i] | `#1640_stop_motion[<i>] No start_time` | У stop-режима отсутствует обязательное время начала. |
| 1640_stop_motion[i] | `#1640_stop_motion[<i>] No stop_time` | У stop-режима отсутствует обязательное время окончания. |
| 1641_stop_motion[i].start_time | `#1641_stop_motion[<i>].start_time <Time exception>` | Некорректный start_time stop. |
| 1641_stop_motion[i].stop_time | `#1641_stop_motion[<i>].stop_time <Time exception>` | Некорректный stop_time stop. |
| 1641_stop_motion.parameters | `#1641_stop_motion.parameters <array/count error>` | Массив stop parameters не соответствует count. |
| 1711_gravity_force | `#1711_gravity_force Invalid value <value> of flag` | Некорректный флаг gravity_force. |
| 1721_gravity_order | `#1721_gravity_order invalid value <value> of gravity order` | Некорректный gravity_order. |
| 1731_gravity_torque | `#1731_gravity_torque Invalid value <value> for flag` | Некорректный флаг gravity_torque. |
| 1741_magnetic_torque | `#1741_magnetic_torque Invalid value <value> for flag` | Некорректный флаг magnetic_torque. |
| 1751_outer_gravity | `#1751_outer_gravity Invalid value <value> of flag` | Некорректный флаг outer_gravity; ANSI-префикс в исходнике сформирован с дефектом. |
| 1761_solar_pressure_force | `#1761_solar_pressure_force Invalid value <value> of flag` | Некорректный флаг solar_pressure_force; ANSI-префикс в исходнике сформирован с дефектом. |
| 1771_solar_pressure_torque | `#1771_solar_pressure_torque Invalid value <value> for flag` | Некорректный флаг solar_pressure_torque. |
| 11_control_order | `#11_control_order No such control element <code>` | В runtime передан неизвестный тип исполнительного органа. |
| 11_apex | `#11_apex Impossible apex <apex>` | Недопустимая вершина пирамиды reaction wheels. |
| 11_rai | `#11_rai Incorrect value of rai = <rai> on solar panel #<i>` | Недопустимый индекс оси вращения solar panel. |
| 21 | `#21 NO PLAN FOR REDISTRIBUTING <N> REACTION WHEELS` | Нет реализованного преобразования 3D-момента для такого количества маховиков. |
| 21 | `#21 NO PLAN FOR COMBINING <N> REACTION WHEELS` | Нет реализованного обратного преобразования моментов такого количества маховиков. |
| 22 | `#22 No polygons given, unable to calculate solar pressure force` | Запрошена сила солнечного давления, но отсутствуют полигоны. |
| 23 | `#23 No transofmation matrirx found for apex <apex>` | Нет transform matrix для apex; опечатки сохранены как фактический вывод. |
| 24 | `#24 Scan modes self overlap` | Два scan-режима перекрываются по времени. |
| 24 | `#24 Stop modes self overlap` | Два stop-режима перекрываются по времени. |
| 24 | `#24 Dump modes self overlap` | Два dump-режима перекрываются по времени. |
| 24 | `#24 Slew modes self overlap` | Два slew-режима перекрываются по времени. |
| 24 | `#24 Scan modes overlap with stop modes` | Scan начинается внутри stop-интервала. |
| 24 | `#24 Stop modes overlap with scan modes` | Stop начинается внутри scan-интервала. |
| 24 | `#24 Dump modes overlap with stop modes` | Dump начинается внутри stop-интервала. |
| 24 | `#24 Stop modes overlap with dump modes` | Stop начинается внутри dump-интервала. |
| 24 | `#24 Slew modes overlap with stop modes` | Slew начинается внутри stop-интервала. |
| 24 | `#24 Stop modes overlap with slew modes` | Stop начинается внутри slew-интервала. |
| 24 | `#24 Slew modes overlap with dump modes` | Slew начинается внутри dump-интервала. |
| 24 | `#24 Dump modes overlap with slew modes` | Dump начинается внутри slew-интервала. |
| — | `вывод отсутствует` | При точном соприкосновении границ stop/scan (`stop_end == scan_start` или `scan_end == stop_start`) `checkAttitudeModes()` возвращает ошибку без сообщения. |
| 251 | `#251 Can't inverse non-square matrix:` | Попытка инвертировать неквадратную матрицу. |
| 251 | `#251 Can't inverse non-square matrix` | В Matrix::inverse найдены недиагональные элементы; текст сообщения неточно описывает условие. |
| 252 | `#252 Can't inverse matrix with 0 on the diagonal` | В используемом алгоритме невозможно обратить матрицу с нулём на диагонали. |
| 31 | `#31 Rotation to a more than 180 degrees per time step on iteration <i> + <phi>` | На итерации attitude integrator вращение за один шаг превышает допустимый предел. |
| 31 | `#31 Too much rotation: phi = <phi>` | Итоговое приращение ориентации за шаг слишком велико. |
| 9 | `#9 No EOP data for given date-time, using last <N> values for interpolation` | Предупреждение: для даты нет EOP, используются последние доступные значения. |
| 9 | `#9 Need at least <t_min> seconds to perform rotation, but only <gap> given` | Предупреждение: времени недостаточно для требуемого slew. |
| 9 | `#9 Solar panel #<i> can not be rotated` | Предупреждение: solar panel не может быть повернута. |
| — | `No model of magnetic field for this year (< 2015 or > 2025)` | Предупреждение без #9: встроенная IGRF-модель ограничена 2015–2025. |
| — | `No polygons given, skipping solar pressure torque` | Предупреждение без кода: solar-pressure torque пропущен. |
| — | `Unable to open koeffs vtk file <filename>` | Не удалось открыть дополнительный файл коэффициентов VTK; используются defaults. |
| — | `Incorrect magnetic field data filename` | Не удалось открыть вспомогательный файл magnetic-field data; код ошибки отсутствует. |
| — | `Unknown operation: <operation>` | Внутренний attitude integrator получил неизвестную операцию; текущий код считает это fatal error. |

## Проверки подготовленной орбиты (patch v7)

| Номер ошибки | Сообщение | Описание |
| --- | --- | --- |
| ORBIT_GRID | `#ORBIT_GRID No exact orbit sample at requested step` | Нет точного конца native шага; нужна производная орбита на сетке SOAP. |
| ORBIT_FORMAT | `#ORBIT_FORMAT Invalid orbit row` | Таблица отсутствует, повреждена, неупорядочена либо не содержит META_STOP. |

## Двигатели и разгрузка (patch v8)

| Номер ошибки | Сообщение | Описание |
| --- | --- | --- |
| THRUSTER_ALLOCATION | `#THRUSTER_ALLOCATION <reason>` | Двигатели не могут создать требуемый момент при заданных тяге, геометрии и остатке топлива либо не пройдена численная проверка распределения. |
| ORBIT_IMPULSE_UNSUPPORTED | `#ORBIT_IMPULSE_UNSUPPORTED Nonzero thrust changes a prescribed orbit` | Импульс двигателя несовместим с неизменяемой табличной орбитой; при чтении OEM допустима только разгрузка с нулевым результирующим поступательным импульсом. |
