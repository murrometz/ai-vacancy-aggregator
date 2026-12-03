import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, setToken } from "../api";

export default function Login() {
	const [email, setEmail] = useState("");
	const [password, setPassword] = useState("");
	const [error, setError] = useState("");
	const [isRegister, setIsRegister] = useState(false);
	const navigate = useNavigate();

	const submit = async (e: React.FormEvent) => {
		e.preventDefault();
		setError("");
		try {
			const data = await api<{ token: string }>(
				`/auth/${isRegister ? "register" : "login"}`,
				{
					method: "POST",
					body: JSON.stringify({ email, password }),
				},
			);
			setToken(data.token);
			navigate("/vacancies");
		} catch (err) {
			setError(
				err instanceof Error ? err.message : "Что-то пошло не так",
			);
		}
	};

	return (
		<div className="login-page">
			<h1>Vacancy Hunter</h1>
			<form onSubmit={submit} className="login-form">
				<input
					type="email"
					placeholder="Email"
					value={email}
					onChange={(e) => setEmail(e.target.value)}
					required
				/>
				<input
					type="password"
					placeholder="Пароль"
					value={password}
					onChange={(e) => setPassword(e.target.value)}
					required
					minLength={8}
				/>
				{error && <div className="error">{error}</div>}
				<button type="submit">
					{isRegister ? "Зарегистрироваться" : "Войти"}
				</button>
				<a
					href="#"
					onClick={(e) => {
						e.preventDefault();
						setIsRegister(!isRegister);
					}}
				>
					{isRegister
						? "Уже есть аккаунт? Войти"
						: "Нет аккаунта? Зарегистрироваться"}
				</a>
			</form>
		</div>
	);
}
