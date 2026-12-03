import { useEffect, useState } from "react";
import { api } from "../api";

interface Resume {
	id: string;
	title: string;
	content: string;
}

interface CoverLetter {
	id: string;
	title: string;
	template_text: string;
	auto_adapt: boolean;
}

export default function Settings() {
	const [resumes, setResumes] = useState<Resume[]>([]);
	const [letters, setLetters] = useState<CoverLetter[]>([]);
	const [title, setTitle] = useState("");
	const [content, setContent] = useState("");
	const [letterTitle, setLetterTitle] = useState("");
	const [letterText, setLetterText] = useState("");
	const [autoAdapt, setAutoAdapt] = useState(false);
	const [message, setMessage] = useState("");
	const [error, setError] = useState("");

	const load = () => {
		api<Resume[]>("/resumes")
			.then(setResumes)
			.catch(() => {});
		api<CoverLetter[]>("/cover-letters")
			.then(setLetters)
			.catch(() => {});
	};
	useEffect(load, []);

	const createResume = async (e: React.FormEvent) => {
		e.preventDefault();
		setError("");
		setMessage("");
		try {
			await api("/resumes", {
				method: "POST",
				body: JSON.stringify({ title, content }),
			});
			setTitle("");
			setContent("");
			setMessage("Резюме сохранено");
			load();
		} catch (err) {
			setError(
				err instanceof Error
					? err.message
					: "Не удалось сохранить резюме",
			);
		}
	};

	const createLetter = async (e: React.FormEvent) => {
		e.preventDefault();
		setError("");
		setMessage("");
		try {
			await api("/cover-letters", {
				method: "POST",
				body: JSON.stringify({
					title: letterTitle,
					template_text: letterText,
					auto_adapt: autoAdapt,
				}),
			});
			setLetterTitle("");
			setLetterText("");
			setAutoAdapt(false);
			setMessage("Сопроводительное письмо сохранено");
			load();
		} catch (err) {
			setError(
				err instanceof Error
					? err.message
					: "Не удалось сохранить письмо",
			);
		}
	};

	return (
		<div className="settings-page">
			<section>
				<h3>Резюме</h3>
				<form onSubmit={createResume} className="settings-form">
					<input
						placeholder="Название (например: PHP Team Lead)"
						value={title}
						onChange={(e) => setTitle(e.target.value)}
						required
					/>
					<textarea
						placeholder="Текст резюме"
						value={content}
						onChange={(e) => setContent(e.target.value)}
						rows={8}
						required
					/>
					<button type="submit">Сохранить</button>
				</form>
				<ul className="plain-list">
					{resumes.map((r) => (
						<li key={r.id} className="muted">
							{r.title}
						</li>
					))}
				</ul>
			</section>

			<section>
				<h3>Сопроводительные письма</h3>
				<form onSubmit={createLetter} className="settings-form">
					<input
						placeholder="Название шаблона"
						value={letterTitle}
						onChange={(e) => setLetterTitle(e.target.value)}
						required
					/>
					<textarea
						placeholder="Текст письма. Можно оставить заполнитель {vacancy_title} — при автоадаптации LLM подставит название вакансии"
						value={letterText}
						onChange={(e) => setLetterText(e.target.value)}
						rows={6}
						required
					/>
					<label className="checkbox-row">
						<input
							type="checkbox"
							checked={autoAdapt}
							onChange={(e) => setAutoAdapt(e.target.checked)}
						/>
						Автоадаптация под вакансию
					</label>
					<button type="submit">Сохранить</button>
				</form>
				<ul className="plain-list">
					{letters.map((l) => (
						<li key={l.id} className="muted">
							{l.title}
							{l.auto_adapt && " · автоадаптация"}
						</li>
					))}
				</ul>
			</section>

			{message && <p className="ok">{message}</p>}
			{error && <p className="error">{error}</p>}
		</div>
	);
}
