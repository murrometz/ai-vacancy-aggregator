import { Navigate, NavLink, Outlet, useNavigate } from "react-router-dom";
import ThemedButton from "./components/ThemedButton";
import { clearToken, getToken } from "./api";

export default function App() {
	const navigate = useNavigate();

	if (!getToken()) {
		return <Navigate to="/login" replace />;
	}

	return (
		<>
			<header className="header">
				<nav className="nav">
					<NavLink to="/vacancies">Вакансии</NavLink>
					<NavLink to="/searches">Поиски</NavLink>
					<NavLink to="/resumes">Резюме</NavLink>
					<NavLink to="/settings">Настройки</NavLink>
					<ThemedButton />
					<button
						className="themed-button nav-logout"
						onClick={() => {
							clearToken();
							navigate("/login");
						}}
					>
						Выйти
					</button>
				</nav>
			</header>
			<main className="main">
				<Outlet />
			</main>
		</>
	);
}
