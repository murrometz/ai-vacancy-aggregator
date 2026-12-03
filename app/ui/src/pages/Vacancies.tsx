import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { api } from "../api";

// поля пары «запрос × вакансия»: скор, категория, статус — это Match,
// паспорт вакансии (контакты, зарплата, текст) — общая Vacancy
interface Vacancy {
	match_id: string;
	vacancy_id: string;
	title: string;
	company_name: string | null;
	company_url: string | null;
	vacancy_url: string;
	source: string;
	raw_text: string | null;
	skills_match: number | null;
	experience_match: number | null;
	average_match: number | null;
	query_conflict: boolean;
	conflict_reasons: string[] | null;
	match_category: string;
	match_summary: string | null;
	low_confidence: boolean;
	work_format: string | null;
	salary_min: number | null;
	salary_max: number | null;
	salary_currency: string | null;
	telegram: string | null;
	email: string | null;
	other_contacts: string | null;
	sender_contact: string | null;
	status: string;
	application_sent: boolean;
	search_query_text: string | null;
}

const TABS: { key: string; label: string }[] = [
	{ key: "match", label: "Подходят" },
	{ key: "conflict", label: "Конфликт с запросом" },
	{ key: "weak", label: "Слабые совпадения" },
	{ key: "other", label: "Отбраковано" },
	{ key: "pending", label: "Ведётся оценка" },
];

// вкладки, где фильтр по скору имеет смысл:
// у "other" скор нулевой по определению, у "pending" его ещё нет —
// min_score на них не отправляем, иначе вкладка всегда пустая
const SCORED_TABS = ["match", "conflict", "weak"];

// расшифровка причин конфликта для меток
const CONFLICT_REASON_LABELS: Record<string, string> = {
	grade: "не тот грейд",
	stack: "нет ключевых технологий из запроса",
	location: "локация/релокация",
	salary: "зарплата ниже желаемой",
	work_format: "формат работы",
	other: "другая причина",
};

const conflictReasonLabel = (r: string) => CONFLICT_REASON_LABELS[r] ?? r;

const MIN_SCORE_KEY = "vacancies.minScore";
const TAB_KEY = "vacancies.tab";

const readMinScore = (): number => {
	const raw = localStorage.getItem(MIN_SCORE_KEY);
	const n = raw == null ? NaN : Number(raw);
	return Number.isInteger(n) && n >= 0 && n <= 100 ? n : 50;
};

const readTab = (): string => {
	const t = localStorage.getItem(TAB_KEY);
	return TABS.some((x) => x.key === t) ? (t as string) : "match";
};

export default function Vacancies() {
	const [items, setItems] = useState<Vacancy[]>([]);
	const [minScore, setMinScore] = useState(readMinScore);
	const [tab, setTab] = useState(readTab);
	const [loading, setLoading] = useState(true);
	const [error, setError] = useState("");
	const [selectedId, setSelectedId] = useState<string | null>(null);

	const scored = SCORED_TABS.includes(tab);

	useEffect(() => {
		setLoading(true);
		const params = new URLSearchParams({ category: tab });
		if (SCORED_TABS.includes(tab)) {
			params.set("min_score", String(minScore));
		}
		api<Vacancy[]>(`/vacancies?${params}`)
			.then(setItems)
			.catch((err) =>
				setError(
					err instanceof Error ? err.message : "Ошибка загрузки",
				),
			)
			.finally(() => setLoading(false));
	}, [minScore, tab]);

	const changeScore = (value: number) => {
		setMinScore(value);
		localStorage.setItem(MIN_SCORE_KEY, String(value));
	};

	const changeTab = (value: string) => {
		setTab(value);
		setSelectedId(null); // выбранная вакансия может не входить в новую вкладку
		localStorage.setItem(TAB_KEY, value);
	};

	// идентификатор пары — match_id, а не id вакансии:
	// одна вакансия может встретиться в нескольких поисках
	const selected = items.find((v) => v.match_id === selectedId) ?? null;

	return (
		<div className="vacancy-layout">
			{/* Колонка 1: фильтры */}
			<aside className="vacancy-filter">
				<div className="card">
					<label className="score-filter">
						Мин. скоринг: {minScore}
						<input
							type="range"
							min={0}
							max={100}
							value={minScore}
							disabled={!scored}
							onChange={(e) => changeScore(+e.target.value)}
						/>
					</label>
					{!scored && (
						<p className="muted">
							Фильтр по скору не применяется на этой вкладке.
						</p>
					)}
					<p className="muted">
						{loading ? "Загрузка..." : `Показано: ${items.length}`}
					</p>
					<p className="muted">
						Кликните по вакансии, чтобы открыть её полностью.
					</p>
				</div>
			</aside>

			{/* Колонка 2: табы над списком */}
			<section className="vacancy-list-col">
				<div className="vacancy-tabs" role="tablist">
					{TABS.map((t) => (
						<button
							key={t.key}
							role="tab"
							aria-selected={t.key === tab}
							className={
								t.key === tab
									? "vacancy-tab vacancy-tab--active"
									: "vacancy-tab"
							}
							onClick={() => changeTab(t.key)}
						>
							{t.label}
						</button>
					))}
				</div>

				{error && <p className="error">{error}</p>}
				{!loading && !error && items.length === 0 && (
					<p className="muted">
						{tab === "pending"
							? "Очередь пуста — всё оценено. Свежие сообщения появятся здесь после следующего цикла воркера."
							: "Пока ничего не найдено. Создайте поиск на вкладке «Поиски»."}
					</p>
				)}
				<ul className="vacancy-list">
					{items.map((v) => (
						<li
							key={v.match_id}
							className={[
								"card",
								"vacancy-item",
								v.match_id === selectedId
									? "vacancy-item--active"
									: "",
							]
								.filter(Boolean)
								.join(" ")}
							onClick={() => setSelectedId(v.match_id)}
						>
							<strong className="vacancy-item-title">
								{v.title}
							</strong>
							{v.company_name && (
								<div className="muted">
									{v.company_name} · {v.source}
								</div>
							)}
							<div className="muted">
								Итог: {v.average_match ?? "—"}
								{v.average_match != null && (
									<>
										{" "}
										(скиллы {v.skills_match ?? "?"} · опыт{" "}
										{v.experience_match ?? "?"})
									</>
								)}
								{v.salary_min != null &&
									` · от ${v.salary_min}${v.salary_currency ?? ""}`}
							</div>
							{v.match_category === "conflict" &&
								v.conflict_reasons &&
								v.conflict_reasons.length > 0 && (
									<div className="muted">
										⚠️{" "}
										{v.conflict_reasons
											.map(conflictReasonLabel)
											.join(", ")}
									</div>
								)}
							{v.match_summary && (
								<div className="muted">{v.match_summary}</div>
							)}
						</li>
					))}
				</ul>
			</section>

			{/* Колонка 3: просмотр */}
			<section className="vacancy-detail">
				{!selected && (
					<div className="card">
						<p className="muted">
							Выберите вакансию из списка слева — здесь появится
							полный текст, контакты и ссылка на источник.
						</p>
					</div>
				)}
				{selected && (
					<div className="card">
						<a
							href={selected.vacancy_url}
							target="_blank"
							rel="noreferrer"
						>
							<strong className="vacancy-detail-title">
								{selected.title}
							</strong>
						</a>
						<div className="muted">
							{selected.company_name ?? "Компания не указана"}
							{selected.company_url && (
								<>
									{" — "}
									<a
										href={selected.company_url}
										target="_blank"
										rel="noreferrer"
									>
										{selected.company_name}
									</a>
								</>
							)}
							{" · "}
							{selected.source}
						</div>
						<div className="muted">
							Итог: {selected.average_match ?? "—"}
							{selected.average_match != null && (
								<>
									{" "}
									(скиллы {selected.skills_match ?? "?"} ·
									опыт {selected.experience_match ?? "?"})
								</>
							)}
							{selected.low_confidence &&
								" · низкая уверенность оценки"}
						</div>
						{selected.match_category === "conflict" &&
							selected.conflict_reasons &&
							selected.conflict_reasons.length > 0 && (
								<div className="muted">
									Конфликт с запросом:{" "}
									{selected.conflict_reasons
										.map(conflictReasonLabel)
										.join(", ")}
								</div>
							)}
						{selected.work_format && (
							<div className="muted">
								Формат: {selected.work_format}
							</div>
						)}
						{(selected.salary_min != null ||
							selected.salary_max != null) && (
							<div className="muted">
								ЗП: {selected.salary_min ?? "?"}
								{" – "}
								{selected.salary_max ?? "?"}{" "}
								{selected.salary_currency ?? ""}
							</div>
						)}
						{(selected.telegram ||
							selected.email ||
							selected.other_contacts ||
							selected.sender_contact) && (
							<div className="muted">
								Контакты: {selected.telegram ?? ""}{" "}
								{selected.email ?? ""}{" "}
								{selected.other_contacts ?? ""}
								{selected.sender_contact && (
									<>
										{" · отправитель: "}
										{selected.sender_contact}
									</>
								)}
							</div>
						)}
						{selected.search_query_text && (
							<div className="muted">
								поиск: {selected.search_query_text}
							</div>
						)}
						{selected.raw_text && (
							<div className="vacancy-text">
								<ReactMarkdown>
									{selected.raw_text}
								</ReactMarkdown>
							</div>
						)}
						<p>
							<a
								href={selected.vacancy_url}
								target="_blank"
								rel="noreferrer"
							>
								→ Открыть вакансию в источнике
							</a>
						</p>
					</div>
				)}
			</section>
		</div>
	);
}
