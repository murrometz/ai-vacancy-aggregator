import { useEffect, useRef, useState } from "react";
import { api, authHeaders } from "../api";

interface ResumeInfo {
	id: string | null;
	chars: number;
	preview: string;
}

const MAX_SIZE = 5 * 1024 * 1024;
const ALLOWED = [".pdf", ".docx", ".doc", ".txt"];

function validate(file: File): string | null {
	const ext = "." + (file.name.split(".").pop() ?? "").toLowerCase();
	if (!ALLOWED.includes(ext)) return "Поддерживаются PDF, DOCX, DOC и TXT";
	if (file.size > MAX_SIZE) return "Файл больше 5 МБ";
	return null;
}

export default function Resume() {
	const [info, setInfo] = useState<ResumeInfo | null>(null);
	const [status, setStatus] = useState("");
	const [error, setError] = useState("");
	const [busy, setBusy] = useState(false);
	const [dragOver, setDragOver] = useState(false);
	const inputRef = useRef<HTMLInputElement>(null);

	useEffect(() => {
		api<ResumeInfo>("/resume/current")
			.then(setInfo)
			.catch(() => {});
	}, []);

	const upload = async (file: File) => {
		setError("");
		setStatus("");
		const problem = validate(file);
		if (problem) {
			setError(problem);
			return;
		}
		setBusy(true);
		const fd = new FormData();
		fd.append("file", file);
		try {
			const res = await fetch("/api/resume/upload", {
				method: "POST",
				body: fd,
				headers: authHeaders(),
			});
			if (!res.ok) {
				const body = await res.json().catch(() => null);
				throw new Error(body?.detail ?? `Ошибка ${res.status}`);
			}
			const data = await res.json();
			setInfo(data);
			setStatus("Резюме загружено и сохранено");
		} catch (err) {
			setError(
				err instanceof Error
					? err.message
					: "Не удалось загрузить файл",
			);
		} finally {
			setBusy(false);
		}
	};

	const onDrop = (e: React.DragEvent) => {
		e.preventDefault();
		setDragOver(false);
		const file = e.dataTransfer.files?.[0];
		if (file) upload(file);
	};

	return (
		<div>
			<h2>Резюме</h2>

			{info?.id ? (
				<p>
					Загружено: {info.chars} символов.
					<div className="muted">{info.preview}…</div>
				</p>
			) : (
				<p className="muted">
					Резюме ещё не загружено. Без него ИИ не сможет сопоставлять
					вакансии с вашим опытом.
				</p>
			)}

			<div
				className={`dropzone ${dragOver ? "dropzone--over" : ""} ${busy ? "dropzone--busy" : ""}`}
				onClick={() => inputRef.current?.click()}
				onDragOver={(e) => {
					e.preventDefault();
					setDragOver(true);
				}}
				onDragLeave={(e) => {
					e.preventDefault();
					setDragOver(false);
				}}
				onDrop={onDrop}
				role="button"
				tabIndex={0}
				onKeyDown={(e) =>
					e.key === "Enter" && inputRef.current?.click()
				}
			>
				<div className="dropzone__icon">📄</div>
				<div className="dropzone__title">
					{busy
						? "Загружаю…"
						: info?.id
							? "Перетащите новый файл, чтобы заменить резюме"
							: "Перетащите файл сюда или нажмите для выбора"}
				</div>
				<div className="dropzone__hint">
					PDF, DOCX, DOC или TXT · до 5 МБ
				</div>
			</div>

			<input
				ref={inputRef}
				type="file"
				accept=".pdf,.docx,.doc,.txt"
				style={{ display: "none" }}
				disabled={busy}
				onChange={(e) => {
					const f = e.target.files?.[0];
					if (f) upload(f);
					e.target.value = "";
				}}
			/>

			{status && <p className="ok">{status}</p>}
			{error && <p className="error">{error}</p>}
		</div>
	);
}
