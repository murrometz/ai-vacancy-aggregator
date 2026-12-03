# Theme App (React + Vite + CSS-переменные)

Учебный проект: переключение темы через React Context без обёрток-дивов.

## Запуск

```bash
npm install
npm run dev
```

Приложение откроется на http://localhost:5173

## Как устроена темизация

1. `src/theme/ThemeContext.tsx` — хранит текущую тему, пишет её в
   `data-theme` на `<html>` и в localStorage.
2. Тема до загрузки React выставляется скриптом в `index.html` (нет мигания).
3. Цвета объявлены CSS-переменными:
   - `src/styles/themes/light.css` — значения по умолчанию (`:root`)
   - `src/styles/themes/dark.css` — переопределение под `[data-theme='dark']`
4. Компоненты не знают про "dark" — они красят себя через `var(--...)`.

## Как добавить тему (например, sepia)

1. Создать `src/styles/themes/sepia.css` с селектором `[data-theme='sepia']`
   и подключить в `src/styles/themes/index.css`.
2. В `Theme` (`ThemeContext.tsx`) добавить `'sepia'` в объединение типов
   и расширить логику `toggleTheme`.
