import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import "./styles/global.css";
import "./styles/themes/index.css";
import ThemeProvider from "./theme/ThemeContext";
import App from "./App";
import Login from "./pages/Login";
import Vacancies from "./pages/Vacancies";
import Searches from "./pages/Searches";
import Settings from "./pages/Settings";
import Resume from "./pages/Resume";

ReactDOM.createRoot(document.getElementById("root")!).render(
	<React.StrictMode>
		<ThemeProvider>
			<BrowserRouter>
				<Routes>
					<Route path="/login" element={<Login />} />
					<Route path="/" element={<App />}>
						<Route
							index
							element={<Navigate to="/vacancies" replace />}
						/>
						<Route path="vacancies" element={<Vacancies />} />
						<Route path="searches" element={<Searches />} />
						<Route path="resumes" element={<Resume />} />
						<Route path="settings" element={<Settings />} />
					</Route>
				</Routes>
			</BrowserRouter>
		</ThemeProvider>
	</React.StrictMode>,
);
