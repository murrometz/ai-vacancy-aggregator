const TOKEN_KEY = "vh_token";

export function getToken(): string | null {
	return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string) {
	localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
	localStorage.removeItem(TOKEN_KEY);
}

export function authHeaders(): Record<string, string> {
	const token = getToken();
	return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function api<T>(
	path: string,
	options: RequestInit = {},
): Promise<T> {
	const headers: Record<string, string> = {
		...(options.headers as Record<string, string>),
		...authHeaders(),
	};
	// Content-Type не ставим по умолчанию:
	// для FormData браузер сам проставит multipart/form-data с boundary
	if (options.body && !(options.body instanceof FormData)) {
		headers["Content-Type"] = "application/json";
	}
	const res = await fetch(`/api${path}`, {
		...options,
		headers,
	});
	if (res.status === 401) {
		// 401 на /auth/* — это ответ самого логина/регистрации
		// (неверный пароль, занятый email), а не протухший токен:
		// отдаём его вызывающему коду как обычную ошибку
		if (path.startsWith("/auth/")) {
			const body = await res.json().catch(() => ({}));
			throw new Error(body.detail || `Ошибка ${res.status}`);
		}
		clearToken();
		window.location.href = "/login";
		throw new Error("Unauthorized");
	}
	if (!res.ok) {
		const body = await res.json().catch(() => ({}));
		throw new Error(body.detail || `Ошибка ${res.status}`);
	}
	return res.json();
}
