import {
	createContext,
	useContext,
	useState,
	useEffect,
	useCallback,
	useMemo,
} from "react";
import type { ReactNode } from "react";
import { api, getToken } from "../api";

export type Theme = "light" | "dark";

interface ThemeContextValue {
	theme: Theme;
	toggleTheme: () => void;
	setTheme: (t: Theme) => void;
}

const STORAGE_KEY = "theme";

const ThemeContext = createContext<ThemeContextValue>({
	theme: "light",
	toggleTheme: () => {},
	setTheme: () => {},
});

export const useTheme = () => useContext(ThemeContext);

// Стартовая тема: сохранённая в localStorage > системная > светлая
function getInitialTheme(): Theme {
	const saved = localStorage.getItem(STORAGE_KEY);
	if (saved === "light" || saved === "dark") return saved;
	return window.matchMedia("(prefers-color-scheme: dark)").matches
		? "dark"
		: "light";
}

export default function ThemeProvider({ children }: { children: ReactNode }) {
	const [theme, setThemeState] = useState<Theme>(getInitialTheme);

	useEffect(() => {
		document.documentElement.dataset.theme = theme;
		localStorage.setItem(STORAGE_KEY, theme);
	}, [theme]);

	// Подтягиваем тему пользователя с сервера (для авторизованного)
	useEffect(() => {
		if (!getToken()) return;
		api<{ theme: Theme }>("/user/theme")
			.then((data) => setThemeState(data.theme))
			.catch(() => {
				/* оффлайн — остаёмся на локальной теме */
			});
	}, []);

	const setTheme = useCallback((t: Theme) => setThemeState(t), []);

	const toggleTheme = useCallback(() => {
		setThemeState((prev) => (prev === "light" ? "dark" : "light"));
	}, []);

	const value = useMemo(
		() => ({ theme, toggleTheme, setTheme }),
		[theme, toggleTheme, setTheme],
	);

	return (
		<ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
	);
}
