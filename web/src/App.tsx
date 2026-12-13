import { ChangeEvent, FormEvent, useMemo, useState } from "react";

type Clip = {
  start: number;
  end: number;
  title: string;
  hook: string;
  reason: string;
  selected: boolean;
};

type Source = {
  source_id: string;
  title: string;
  duration: number;
  filename?: string;
};

type RenderResult = {
  title: string;
  start: number;
  end: number;
  download_url?: string;
  error?: string;
};

const formatTime = (seconds: number) => {
  const mins = Math.floor(seconds / 60).toString().padStart(2, "0");
  const secs = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${mins}:${secs}`;
};

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = payload.detail;
    throw new Error(typeof detail === "string" ? detail : "درخواست انجام نشد.");
  }
  return payload as T;
}

export default function App() {
  const [youtubeUrl, setYoutubeUrl] = useState("");
  const [source, setSource] = useState<Source | null>(null);
  const [clips, setClips] = useState<Clip[]>([]);
  const [results, setResults] = useState<RenderResult[]>([]);
  const [mode, setMode] = useState<"crop_center" | "blur_bg">("crop_center");
  const [busy, setBusy] = useState<"" | "upload" | "analyze" | "render">("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const selectedCount = useMemo(
    () => clips.filter((clip) => clip.selected).length,
    [clips],
  );

  function resetResults() {
    setClips([]);
    setResults([]);
    setError("");
    setNotice("");
  }

  async function uploadFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    resetResults();
    setSource(null);
    setYoutubeUrl("");
    setBusy("upload");
    try {
      const body = new FormData();
      body.append("video", file);
      const uploaded = await requestJson<Source>("/api/videos/upload", {
        method: "POST",
        body,
      });
      setSource(uploaded);
      setNotice(`«${uploaded.filename ?? file.name}» آمادهٔ پردازش است.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "بارگذاری ناموفق بود.");
    } finally {
      setBusy("");
      event.target.value = "";
    }
  }

  async function analyze(event: FormEvent) {
    event.preventDefault();
    if (!source && !youtubeUrl.trim()) {
      setError("لینک ویدئو را وارد یا یک فایل را بارگذاری کنید.");
      return;
    }
    resetResults();
    setBusy("analyze");
    try {
      const currentSource =
        source ??
        (await requestJson<Source>("/api/videos/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ youtube_url: youtubeUrl.trim() }),
        }));
      setSource(currentSource);
      const payload = await requestJson<{ video: { title: string; duration: number }; clips: Omit<Clip, "selected">[] }>(
        "/api/videos/analyze",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source_id: currentSource.source_id }),
        },
      );
      setClips(payload.clips.map((clip) => ({ ...clip, selected: true })));
      setNotice(`${payload.clips.length} پیشنهاد از «${payload.video.title}» آماده شد.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "تحلیل ویدئو ناموفق بود.");
    } finally {
      setBusy("");
    }
  }

  function updateClip(index: number, patch: Partial<Clip>) {
    setClips((current) =>
      current.map((clip, clipIndex) =>
        clipIndex === index ? { ...clip, ...patch } : clip,
      ),
    );
  }

  async function addManualClip() {
    let currentSource = source;
    if (!currentSource && youtubeUrl.trim()) {
      setBusy("upload");
      try {
        currentSource = await requestJson<Source>("/api/videos/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ youtube_url: youtubeUrl.trim() }),
        });
        setSource(currentSource);
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "دریافت ویدئو ناموفق بود.");
        setBusy("");
        return;
      }
      setBusy("");
    }
    setClips((current) => [
      ...current,
      {
        start: 0,
        end: Math.min(25, currentSource?.duration ?? 58),
        title: `کلیپ دستی ${current.length + 1}`,
        hook: "",
        reason: "بازه و عنوان را متناسب با ویدئو تنظیم کنید.",
        selected: true,
      },
    ]);
    setError("");
    setNotice("بازهٔ دستی اضافه شد؛ زمان شروع و پایان را تنظیم کنید.");
  }

  async function renderClips() {
    const selected = clips.filter((clip) => clip.selected);
    if (!selected.length) {
      setError("برای خروجی، دست‌کم یک کلیپ انتخاب کنید.");
      return;
    }
    setBusy("render");
    setError("");
    setResults([]);
    try {
      const payload = await requestJson<{ clips: RenderResult[] }>("/api/videos/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(source ? { source_id: source.source_id } : { youtube_url: youtubeUrl.trim() }),
          mode,
          clips: selected.map(({ start, end, title, hook, reason }) => ({
            start,
            end,
            title,
            hook,
            reason,
          })),
        }),
      });
      setResults(payload.clips);
      setNotice("پردازش پایان یافت؛ خروجی‌های آماده را از همین صفحه دریافت کنید.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ساخت کلیپ ناموفق بود.");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="#" aria-label="استودیو کلیپ ویرال سهیل">
          <span className="brand-mark">س</span>
          <span>
            <strong>SOHEIL</strong>
            <small>VIRAL STUDIO</small>
          </span>
        </a>
        <div className="side-label">فضای کاری</div>
        <button className="nav-item active"><span>✦</span> استودیو کلیپ</button>
        <button className="nav-item" onClick={() => setNotice("پروژه‌ها پس از فعال‌شدن ذخیره‌سازی دائمی در دسترس خواهند بود.")}><span>▤</span> پروژه‌های من</button>
        <button className="nav-item" onClick={() => setNotice("اتصال آمار کانال در نقشه‌راه نسخه‌های بعدی است.")}><span>◷</span> تحلیل کانال</button>
        <div className="sidebar-bottom">
          <div className="user-avatar">س</div>
          <div><strong>سهیل</strong><small>استودیوی شخصی</small></div>
          <span className="online-dot" />
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <div className="breadcrumb">استودیو <span>/</span> <strong>ساخت کلیپ جدید</strong></div>
          <div className="topbar-right"><span className="system-status"><i /> موتور رندر آماده</span><button className="help-button" title="راهنما">؟</button></div>
        </header>

        <div className="workspace">
          <section className="welcome-row">
            <div>
              <div className="eyebrow"><span className="sparkle">✦</span> استودیوی هوشمند تولید محتوا</div>
              <h1>لحظه‌های ماندگار را<br /><em>به کلیپ‌های ویرال</em> تبدیل کن.</h1>
              <p>ویدئوی بلندت را وارد کن؛ لحظه‌های جذاب را پیدا کن و برای انتشار آماده‌شان کن.</p>
            </div>
            <div className="welcome-art" aria-hidden="true">
              <div className="art-ring ring-one" /><div className="art-ring ring-two" />
              <div className="phone-frame"><div className="phone-video"><span>▶</span></div><i /><i /><i /></div>
              <span className="art-tag tag-short">#SHORTS</span><span className="art-tag tag-reels">✦ REELS</span>
            </div>
          </section>

          <section className="studio-grid">
            <div className="panel source-panel">
              <div className="panel-heading">
                <div className="step-number">01</div>
                <div><h2>ویدئوی منبع</h2><p>لینک YouTube یا فایل ویدئویی‌ات را اضافه کن.</p></div>
              </div>
              <form onSubmit={analyze}>
                <label className="field-label" htmlFor="youtube-url">لینک ویدئوی YouTube</label>
                <div className="url-field">
                  <span className="youtube-mark">▶</span>
                  <input
                    id="youtube-url"
                    type="url"
                    value={youtubeUrl}
                    onChange={(event) => {
                      setYoutubeUrl(event.target.value);
                      setSource(null);
                      resetResults();
                    }}
                    placeholder="https://youtube.com/watch?v=..."
                    dir="ltr"
                    disabled={busy !== ""}
                  />
                  <span className="url-lock">↗</span>
                </div>
                <div className="or-divider"><span>یا</span></div>
                <label className={`upload-zone ${busy === "upload" ? "disabled" : ""}`}>
                  <input type="file" accept=".mp4,.mov,.mkv,.webm,video/mp4,video/quicktime,video/webm" onChange={uploadFile} disabled={busy !== ""} />
                  <span className="upload-icon">↑</span>
                  <strong>{source?.filename ?? "فایل ویدئویی را انتخاب یا اینجا رها کن"}</strong>
                  <small>MP4، MOV، MKV یا WebM · حداکثر ۱ گیگابایت</small>
                </label>
                {source && <div className="source-ready"><span>✓</span> فایل آماده است · {formatTime(source.duration)}</div>}
                <div className="form-footer">
                  <span className="safe-note">🔒 فایل‌ها روی سرور خودت پردازش می‌شوند.</span>
                  <div className="action-group">
                    <button className="manual-button" type="button" onClick={addManualClip} disabled={busy !== "" || (!source && !youtubeUrl.trim())}>+ بازهٔ دستی</button>
                    <button className="primary-button" type="submit" disabled={busy !== ""}>
                      {busy === "analyze" ? <><span className="spinner" /> در حال تحلیل</> : <>تحلیل و پیشنهاد کلیپ <span>←</span></>}
                    </button>
                  </div>
                </div>
              </form>
            </div>

            <div className="panel settings-panel">
              <div className="panel-heading">
                <div className="step-number">02</div>
                <div><h2>تنظیم خروجی</h2><p>ظاهر کلیپ عمودی را انتخاب کن.</p></div>
              </div>
              <div className="setting-label">قالب تصویر</div>
              <div className="aspect-card">
                <div className="aspect-preview"><span /></div>
                <div><strong>عمودی · 9:16</strong><small>مناسب Shorts، Reels و TikTok</small></div>
                <span className="checkmark">✓</span>
              </div>
              <div className="setting-label mode-label">پس‌زمینهٔ ویدئو</div>
              <div className="mode-options">
                <button className={`mode-option ${mode === "crop_center" ? "chosen" : ""}`} onClick={() => setMode("crop_center")} type="button">
                  <span className="mode-icon crop-icon">▣</span><strong>برش هوشمند</strong><small>پر کردن قاب عمودی</small>
                </button>
                <button className={`mode-option ${mode === "blur_bg" ? "chosen" : ""}`} onClick={() => setMode("blur_bg")} type="button">
                  <span className="mode-icon blur-icon">▧</span><strong>پس‌زمینه محو</strong><small>حفظ قاب کامل ویدئو</small>
                </button>
              </div>
              <div className="quality-note"><span>✧</span> خروجی MP4 · H.264 · 1080×1920</div>
            </div>
          </section>

          {(error || notice) && <div className={`message ${error ? "error" : "success"}`} role="status">{error || notice}<button onClick={() => { setError(""); setNotice(""); }} aria-label="بستن">×</button></div>}

          {clips.length > 0 && (
            <section className="clips-section">
              <div className="section-heading">
                <div><div className="eyebrow">پیشنهاد هوشمند</div><h2>لحظه‌هایی که ارزش دیده‌شدن دارند <span className="count-pill">{clips.length}</span></h2></div>
                <button className="primary-button render-button" onClick={renderClips} disabled={busy !== "" || selectedCount === 0}>
                  {busy === "render" ? <><span className="spinner" /> در حال ساخت</> : <>ساخت {selectedCount} کلیپ منتخب <span>←</span></>}
                </button>
              </div>
              <p className="review-hint">زمان‌بندی و متن پیشنهادی را پیش از ساخت بازبینی کن؛ پیشنهاد هوش مصنوعی ممکن است نیاز به اصلاح داشته باشد.</p>
              <div className="clip-list">
                {clips.map((clip, index) => (
                  <article className={`clip-card ${clip.selected ? "is-selected" : ""}`} key={`${clip.start}-${index}`}>
                    <label className="clip-check"><input type="checkbox" checked={clip.selected} onChange={(event) => updateClip(index, { selected: event.target.checked })} /><span /></label>
                    <div className="clip-preview">
                      {source && <video src={`/api/videos/${source.source_id}/preview#t=${clip.start},${clip.end}`} controls preload="metadata" playsInline aria-label={`پیش‌نمایش ${clip.title}`} />}
                      <small>{formatTime(clip.start)} — {formatTime(clip.end)}</small><b>9:16</b>
                    </div>
                    <div className="clip-details">
                      <div className="clip-title-row"><span className="clip-index">کلیپ {String(index + 1).padStart(2, "0")}</span><span className="ai-chip">✦ پیشنهاد AI</span></div>
                      <input className="clip-title-input" aria-label="عنوان کلیپ" value={clip.title} onChange={(event) => updateClip(index, { title: event.target.value })} />
                      <p className="clip-hook">{clip.hook || clip.reason}</p>
                      <div className="clip-times">
                        <label>شروع <input type="number" min="0" step="0.1" value={clip.start} onChange={(event) => updateClip(index, { start: Number(event.target.value) })} /> ثانیه</label>
                        <span>←</span>
                        <label>پایان <input type="number" min="0" step="0.1" value={clip.end} onChange={(event) => updateClip(index, { end: Number(event.target.value) })} /> ثانیه</label>
                        <span className="duration-chip">{Math.max(0, Math.round(clip.end - clip.start))} ثانیه</span>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          )}

          {results.length > 0 && (
            <section className="results-section">
              <div className="section-heading"><div><div className="eyebrow">خروجی آماده</div><h2>کلیپ‌های ساخته‌شده</h2></div></div>
              <div className="result-grid">
                {results.map((result, index) => (
                  <article className="result-card" key={`${result.download_url ?? result.title}-${index}`}>
                    {result.download_url ? <video className="result-video" src={result.download_url} controls preload="metadata" playsInline aria-label={`پیش‌نمایش ${result.title}`} /> : <div className="result-thumb">خطا</div>}
                    <strong>{result.title}</strong>
                    {result.download_url ? <a href={result.download_url} className="download-button" download>دریافت MP4 <span>↓</span></a> : <p className="result-error">{result.error}</p>}
                  </article>
                ))}
              </div>
            </section>
          )}
          <footer className="page-footer"><span>استودیو کلیپ ویرال سهیل</span><span>ساخته‌شده برای روایت بهتر ✦</span></footer>
        </div>
      </main>
    </div>
  );
}
