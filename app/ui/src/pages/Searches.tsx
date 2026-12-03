import { useEffect, useState } from "react";
import { api } from "../api";

interface SearchItem {
	id: string;
	query_text: string;
	telegram_channels: string;
	work_format: string | null;
	salary_min: number | null;
	salary_max: number | null;
	resume_id: string | null;
	is_active: boolean;
	ranked_channels: string | null;
	channels_ranked_at: string | null;
}

interface Resume {
	id: string;
	title: string;
}

const MAX_MANUAL_CHANNELS = 10;
const STALE_DAYS = 30;

const channelsStale = (iso: string | null) =>
	iso
		? Date.now() - new Date(iso).getTime() > STALE_DAYS * 24 * 3600 * 1000
		: false;

export default function Searches() {
	const [items, setItems] = useState<SearchItem[]>([]);
	const [resumes, setResumes] = useState<Resume[]>([]);
	const [queryText, setQueryText] = useState("");
	const [channels, setChannels] = useState("");
	const [workFormat, setWorkFormat] = useState("");
	const [salaryMin, setSalaryMin] = useState("");
	const [salaryMax, setSalaryMax] = useState("");
	const [resumeId, setResumeId] = useState("");
	const [message, setMessage] = useState("");
	const [error, setError] = useState("");

	const [refreshingId, setRefreshingId] = useState<string | null>(null);

	const fmtDate = (iso: string | null) =>
		iso
			? new Date(iso).toLocaleDateString("ru-RU", {
					day: "2-digit",
					month: "2-digit",
					year: "numeric",
				})
			: "—";

	const refreshChannels = async (id: string) => {
		setError("");
		setMessage("");
		setRefreshingId(id);
		try {
			await api(`/searches/${id}/refresh-channels`, { method: "POST" });
			setMessage("Каналы пересобраны.");
			load();
		} catch (err) {
			setError(
				err instanceof Error
					? err.message
					: "Не удалось обновить каналы",
			);
		} finally {
			setRefreshingId(null);
		}
	};

	const load = () => {
		api<SearchItem[]>("/searches")
			.then(setItems)
			.catch((err) =>
				setError(
					err instanceof Error ? err.message : "Ошибка загрузки",
				),
			);
		api<Resume[]>("/resume")
			.then(setResumes)
			.catch(() => {
				/* список резюме не критичен для создания поиска */
			});
	};
	useEffect(load, []);

	const create = async (e: React.FormEvent) => {
		e.preventDefault();
		setError("");
		setMessage("");
		// страховка на фронте: бэкенд в SearchIn проверит то же самое,
		// но сообщение здесь пользователь видит сразу, без запроса
		const manualChannels = channels
			.split(",")
			.map((c) => c.trim())
			.filter(Boolean);
		if (manualChannels.length > MAX_MANUAL_CHANNELS) {
			setError(
				"Не больше 10 каналов на поиск — это страховка от раздувания расходов на скоринг",
			);
			return;
		}
		try {
			await api("/searches", {
				method: "POST",
				body: JSON.stringify({
					query_text: queryText,
					telegram_channels: channels,
					work_format: workFormat || null,
					salary_min: salaryMin ? +salaryMin : null,
					salary_max: salaryMax ? +salaryMax : null,
					// resume_id — это UUID-строка, +resumeId дал бы NaN
					resume_id: resumeId || null,
				}),
			});
			setQueryText("");
			setChannels("");
			setMessage("Поиск создан. Запустите сбор кнопкой на карточке.");
			load();
		} catch (err) {
			setError(
				err instanceof Error ? err.message : "Не удалось создать поиск",
			);
		}
	};

	// const collect = async (id: string) => {
	// setError("");
	// setMessage("");
	// try {
	// // бэкенд отвечает 202 и {"started": true}: сбор идёт фоновой задачей,
	// // поэтому счётчик сохранённых вакансий в ответе недоступен
	// await api<{ started: boolean }>(`/vacancies/collect/${id}`, {
	// method: "POST",
	// });
	// setMessage(
	// "Сбор запущен: свежие вакансии с HH появятся на вкладке «Вакансии» через пару минут.",
	// );
	// } catch (err) {
	// setError(err instanceof Error ? err.message : "Сбор не удался");
	// }
	// };

	const remove = async (id: string) => {
		setError("");
		try {
			await api(`/searches/${id}`, { method: "DELETE" });
			load();
		} catch (err) {
			setError(
				err instanceof Error ? err.message : "Не удалось удалить поиск",
			);
		}
	};

	return (
		<div>
			<form onSubmit={create} className="search-form">
				<textarea
					placeholder="Что искать (свободный текст)"
					value={queryText}
					onChange={(e) => setQueryText(e.target.value)}
					required
				/>
				<input
					placeholder="Telegram-каналы через запятую: @php_jobs,@remote_work"
					value={channels}
					onChange={(e) => setChannels(e.target.value)}
				/>
				<p className="muted">Не больше 10 каналов.</p>
				<input
					placeholder="Формат работы (remote/office/hybrid)"
					value={workFormat}
					onChange={(e) => setWorkFormat(e.target.value)}
				/>
				<div className="salary-row">
					<input
						type="number"
						placeholder="ЗП от"
						value={salaryMin}
						onChange={(e) => setSalaryMin(e.target.value)}
					/>
					<input
						type="number"
						placeholder="ЗП до"
						value={salaryMax}
						onChange={(e) => setSalaryMax(e.target.value)}
					/>
				</div>
				<select
					value={resumeId}
					onChange={(e) => setResumeId(e.target.value)}
				>
					<option value="">Резюме не выбрано</option>
					{resumes.map((r) => (
						<option key={r.id} value={r.id}>
							{r.title}
						</option>
					))}
				</select>
				<button type="submit">Создать поиск</button>
			</form>

			{message && <p className="ok">{message}</p>}
			{error && <p className="error">{error}</p>}

			<ul className="vacancy-list">
				{items.map((s) => (
					<li key={s.id} className="card">
						<strong>{s.query_text}</strong>
						<div className="muted">
							каналы: {s.telegram_channels || "—"} · формат:{" "}
							{s.work_format || "любой"} · ЗП:{" "}
							{s.salary_min ?? "—"}–{s.salary_max ?? "—"} ·
							резюме: {s.resume_id ?? "не выбрано"}
						</div>
						<div className="search-actions">
							<button
								onClick={() => refreshChannels(s.id)}
								disabled={refreshingId === s.id}
							>
								{refreshingId === s.id
									? "Обновляю…"
									: "↻ Обновить каналы"}
							</button>
							<span className="muted channels-meta">
								Каналы от {fmtDate(s.channels_ranked_at)}
							</span>
							{channelsStale(s.channels_ranked_at) && (
								<span className="muted channels-stale">
									Каналы выбраны больше 30 дней назад —
									обновите
								</span>
							)}
							<button
								className="danger"
								onClick={() => remove(s.id)}
							>
								Удалить
							</button>
						</div>
					</li>
				))}
			</ul>
		</div>
	);
}
