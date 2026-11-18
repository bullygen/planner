/* Контракт доверенных расширений клиента. Ядро не знает физических сценариев. */
'use strict';
var UIExtensions = (() => {
  function create({importModule = url => import(url)} = {}) {
    const installed = [], names = new Set();
    const values = (hook, ...args) => installed.map(extension => extension[hook]?.(...args)).filter(value => value !== undefined);
    return {
      async load(descriptors, host) {
        for (const descriptor of descriptors) {
          if (names.has(descriptor.name)) continue;
          const fragments = [];
          try {
            for (const [slot, url] of Object.entries(descriptor.fragments || {})) {
              const container = host.$('extension-' + slot);
              if (!container) throw new Error('Неизвестное место панели: ' + slot);
              // Ответ сервера — статический файл установленного пакета, не проект.
              const response = await host.api(url, {raw: true});
              const template = document.createElement('template');
              template.innerHTML = await response.text();
              const wrapper = document.createElement('div');
              wrapper.dataset.extension = descriptor.name;
              wrapper.append(template.content);container.append(wrapper);fragments.push(wrapper);
            }
            const module = await importModule(descriptor.module);
            const extension = await module.install(host);
            for (const field of ['operations', 'metricLabels', 'plots']) {
              const keys = new Set(installed.flatMap(item => Object.keys(item[field] || {})));
              for (const key of Object.keys(extension[field] || {})) if (keys.has(key)) throw new Error('Повторное представление: ' + key);
            }
            installed.push(extension);names.add(descriptor.name);
          } catch (error) {
            for (const wrapper of fragments) wrapper.remove();
            throw error;
          }
        }
      },
      values,
      value(hook, ...args) {
        const result = values(hook, ...args);
        if (result.length > 1) throw new Error('Несколько расширений определяют ' + hook);
        return result[0];
      },
      allow(hook, ...args) {return values(hook, ...args).every(value => value !== false);},
      any(hook, ...args) {return values(hook, ...args).some(Boolean);},
      emit(hook, ...args) {values(hook, ...args);},
      async emitAsync(hook, ...args) {for (const extension of installed) await extension[hook]?.(...args);},
      mapping(field) {return Object.assign({}, ...installed.map(extension => extension[field] || {}));}
    };
  }
  return {create};
})();
