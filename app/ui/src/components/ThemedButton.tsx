import { useTheme } from "../theme/ThemeContext";
import { api } from "../api";

export default function ThemedButton() {
	const { theme, toggleTheme } = useTheme();

	async function changeTheme() {
		const newTheme = theme === "light" ? "dark" : "light";

		toggleTheme();
		try {
			await api("/user/theme", {
				method: "PUT",
				body: JSON.stringify({ theme: newTheme }),
			});
		} catch (error) {
			console.error("Не удалось сохранить тему:", error);
			toggleTheme(); // откат, если сервер не принял
			alert("Ошибка сохранения темы");
		}
	}

	return (
		<button className="themed-button" onClick={changeTheme}>
			Тема: {theme}
		</button>
	);
}
