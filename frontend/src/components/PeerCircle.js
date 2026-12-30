import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { API_URL } from '../config';
import { apiFetch } from '../utils/apiHelper';
import { sanitizeInput } from '../utils/sanitize';
import { stripEmoji } from '../utils/sanitizeText';

const formatTime = (value) => {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
};

const formatMutedUntil = (value) => {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
};

const PeerCircle = () => {
  const navigate = useNavigate();
  const [circles, setCircles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [activeId, setActiveId] = useState(null);
  const [thread, setThread] = useState(null);
  const [threadLoading, setThreadLoading] = useState(false);
  const [joiningId, setJoiningId] = useState(null);
  const [newMessage, setNewMessage] = useState('');
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState('');
  const endRef = useRef(null);

  const loadCircles = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await apiFetch(`${API_URL}/circles`);
      if (!res.ok) {
        throw new Error(
          res.status === 401
            ? 'Your session has expired. Sign in again to view circles.'
            : 'We could not load the circles. Please try again.'
        );
      }
      const data = await res.json();
      setCircles(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err.message || 'We could not load the circles. Please try again.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCircles();
  }, [loadCircles]);

  const loadThread = useCallback(async (circleId) => {
    if (!circleId) return;
    setThreadLoading(true);
    try {
      const res = await apiFetch(`${API_URL}/circles/${circleId}/messages`);
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not load this circle chat.');
      }
      const data = await res.json();
      setThread(data);
    } catch (err) {
      setNotice(err.message || 'Could not load this circle chat.');
    } finally {
      setThreadLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!activeId) {
      setThread(null);
      return undefined;
    }
    loadThread(activeId);
    const timer = setInterval(() => loadThread(activeId), 5000);
    return () => clearInterval(timer);
  }, [activeId, loadThread]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [thread?.messages]);

  const activeCircle = circles.find((circle) => circle.id === activeId) || null;

  const selectCircle = (circle) => {
    setNotice('');
    setActiveId(circle.id);
  };

  const joinCircle = async (circle) => {
    setNotice('');
    if (!circle.training_passed) {
      navigate('/training');
      return;
    }
    setJoiningId(circle.id);
    try {
      const res = await apiFetch(`${API_URL}/circles/${circle.id}/join`, { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (res.status === 403) {
        const trainingUrl = (data.detail && data.detail.training_url) || '/training';
        navigate(trainingUrl);
        return;
      }
      if (!res.ok) {
        const detail = data.detail;
        setNotice(typeof detail === 'string' ? detail : 'Could not join this circle.');
        return;
      }
      setCircles((prev) =>
        prev.map((item) =>
          item.id === circle.id
            ? { ...item, is_member: true, member_count: (item.member_count || 0) + 1 }
            : item
        )
      );
      setActiveId(circle.id);
    } catch (err) {
      setNotice(err.message || 'Could not join this circle.');
    } finally {
      setJoiningId(null);
    }
  };

  const sendMessage = async () => {
    const text = sanitizeInput(newMessage.trim());
    if (!text || !activeId || sending) return;
    setSending(true);
    setNotice('');
    try {
      const res = await apiFetch(`${API_URL}/circles/${activeId}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: text }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = data.detail;
        setNotice(
          typeof detail === 'string'
            ? detail
            : (detail && detail.message) || 'Message was not sent.'
        );
        setNewMessage('');
        await Promise.all([loadThread(activeId), loadCircles()]);
        return;
      }
      setNewMessage('');
      if (data.flagged) {
        setNotice('A support team member was notified so someone can check in.');
      }
      await Promise.all([loadThread(activeId), loadCircles()]);
    } catch (err) {
      setNotice(err.message || 'Message was not sent.');
    } finally {
      setSending(false);
    }
  };

  const isMember = Boolean(thread?.is_member ?? activeCircle?.is_member);
  const isMuted = Boolean(thread?.is_muted ?? activeCircle?.is_muted);
  const mutedUntil = thread?.muted_until || activeCircle?.muted_until;

  return (
    <main className="circles-page">
      <header className="circles-topbar">
        <Link className="circles-brand" to="/dashboard" aria-label="Afya Connect dashboard">
          <span className="circles-brand-mark" aria-hidden="true">A</span>
          <span>Afya Connect</span>
        </Link>
        <div className="circles-page-title">
          <h1>Peer Support Circles</h1>
          <p>Moderated groups for students at your university</p>
        </div>
        <Link className="circles-back-link" to="/dashboard">Back to dashboard</Link>
      </header>

      <section className="circles-workspace" aria-label="Peer support circles">
        <aside className="circles-list">
          <div className="circles-list-heading">
            <div>
              <h2>Circles</h2>
              <p>Group chats only. No private messages.</p>
            </div>
            {!loading && circles.length > 0 && (
              <span className="circles-count">{circles.length}</span>
            )}
          </div>

          <div className="circles-list-body">
            {loading ? (
              <p className="circles-note" role="status">Loading circles...</p>
            ) : error ? (
              <div className="circles-note circles-note-error" role="alert">
                <p>{error}</p>
                <button type="button" className="circles-secondary" onClick={loadCircles}>
                  Try again
                </button>
              </div>
            ) : circles.length === 0 ? (
              <p className="circles-note">
                No active circles for your university yet. Circles appear here when they are created.
              </p>
            ) : (
              circles.map((circle) => {
                const selected = circle.id === activeId;
                const initial = (circle.name || 'C').trim().charAt(0).toUpperCase();
                return (
                  <div
                    className={`circles-card${selected ? ' selected' : ''}`}
                    key={circle.id}
                  >
                    <button
                      type="button"
                      className="circles-card-main"
                      onClick={() => selectCircle(circle)}
                      aria-current={selected ? 'true' : undefined}
                    >
                      <span className="circles-avatar" aria-hidden="true">{initial}</span>
                      <span className="circles-card-copy">
                        <strong>{circle.name}</strong>
                        <span className="circles-meta">
                          {circle.member_count} {circle.member_count === 1 ? 'member' : 'members'}
                        </span>
                        {circle.description && (
                          <span className="circles-desc">{circle.description}</span>
                        )}
                      </span>
                    </button>
                    <div className="circles-card-actions">
                      {circle.is_member ? (
                        <span className="circles-badge circles-badge-joined">Joined</span>
                      ) : (
                        <button
                          type="button"
                          className="circles-join"
                          onClick={() => joinCircle(circle)}
                          disabled={joiningId === circle.id}
                        >
                          {joiningId === circle.id ? 'Joining...' : 'Join'}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </aside>

        <section className="circles-chat" aria-label="Active circle chat">
          {activeCircle ? (
            <>
              <div className="circles-chat-header">
                <div>
                  <h2>{activeCircle.name}</h2>
                  <p>
                    {isMember ? 'You are a member of this circle' : 'Read-only preview for non-members'}
                  </p>
                </div>
              </div>

              {notice && (
                <div className="circles-notice" role="status">{notice}</div>
              )}

              <div className="circles-messages">
                {threadLoading && !thread ? (
                  <p className="circles-note">Loading messages...</p>
                ) : !thread || thread.messages.length === 0 ? (
                  <div className="circles-empty">
                    <p>No messages yet. Be the first to share a check-in.</p>
                  </div>
                ) : (
                  thread.messages.map((message) => (
                    <article className="circles-message" key={message.id}>
                      <span className="circles-message-avatar" aria-hidden="true">
                        {(message.author_name || 'M').trim().charAt(0).toUpperCase()}
                      </span>
                      <div className="circles-message-body">
                        <div className="circles-message-top">
                          <strong>{message.author_name || 'Member'}</strong>
                          <time dateTime={message.created_at}>{formatTime(message.created_at)}</time>
                        </div>
                        <p className="circles-bubble">
                          {message.content}
                          {message.flagged && (
                            <span className="circles-flag">Support team notified</span>
                          )}
                        </p>
                      </div>
                    </article>
                  ))
                )}
                <div ref={endRef} />
              </div>

              {isMember && !isMuted ? (
                <footer className="circles-input-area">
                  <div className="circles-input-wrap">
                    <textarea
                      value={newMessage}
                      onChange={(event) => setNewMessage(stripEmoji(event.target.value))}
                      maxLength={2000}
                      rows={1}
                      placeholder="Write a supportive message..."
                      className="circles-textarea"
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' && !event.shiftKey) {
                          event.preventDefault();
                          sendMessage();
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="circles-send"
                      onClick={sendMessage}
                      disabled={!newMessage.trim() || sending}
                    >
                      {sending ? '...' : 'Send'}
                    </button>
                  </div>
                  <p className="circles-rule-note">
                    Messages are reviewed by safety tools. Insults and threats lead to a mute.
                  </p>
                </footer>
              ) : isMember && isMuted ? (
                <footer className="circles-readonly">
                  <strong>You are muted in this circle.</strong>
                  <span>
                    You can post again after {formatMutedUntil(mutedUntil) || '24 hours'}.
                  </span>
                </footer>
              ) : (
                <footer className="circles-readonly">
                  <strong>Read-only for non-members.</strong>
                  <span>Join this circle to post messages.</span>
                  <button
                    type="button"
                    className="circles-join"
                    onClick={() => joinCircle(activeCircle)}
                    disabled={joiningId === activeCircle.id}
                  >
                    {joiningId === activeCircle.id
                      ? 'Joining...'
                      : activeCircle.training_passed
                        ? 'Join circle'
                        : 'Start Listening Training'}
                  </button>
                </footer>
              )}
            </>
          ) : (
            <div className="circles-empty-state">
              <h2>Select a circle</h2>
              <p>Choose a circle from the list to read the group chat.</p>
            </div>
          )}
        </section>
      </section>

      <style>{`
        .circles-page { min-height: 100vh; background: #F9FAFB; font-family: 'Plus Jakarta Sans', sans-serif; display: flex; flex-direction: column; }
        .circles-topbar { display: flex; align-items: center; gap: 1rem; padding: 1rem 1.5rem; background: white; border-bottom: 1px solid #E5E7EB; flex-wrap: wrap; }
        .circles-brand { display: flex; align-items: center; gap: 0.5rem; text-decoration: none; color: #111827; font-weight: 700; }
        .circles-brand-mark { width: 30px; height: 30px; border-radius: 8px; background: #2E7D32; color: white; display: grid; place-items: center; }
        .circles-page-title { flex: 1; min-width: 200px; }
        .circles-page-title h1 { margin: 0; font-size: 1.15rem; color: #111827; }
        .circles-page-title p { margin: 0; font-size: 0.85rem; color: #6B7280; }
        .circles-back-link { color: #2E7D32; text-decoration: none; font-weight: 600; font-size: 0.9rem; }
        .circles-workspace { flex: 1; display: grid; grid-template-columns: 330px 1fr; gap: 1rem; padding: 1rem 1.5rem 1.5rem; min-height: 0; }
        .circles-list, .circles-chat { background: white; border: 1px solid #E5E7EB; border-radius: 14px; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
        .circles-list-heading { display: flex; justify-content: space-between; align-items: center; padding: 1rem; border-bottom: 1px solid #E5E7EB; }
        .circles-list-heading h2 { margin: 0; font-size: 1rem; color: #111827; }
        .circles-list-heading p { margin: 0; font-size: 0.78rem; color: #6B7280; }
        .circles-count { background: #E8F5E9; color: #2E7D32; font-weight: 700; border-radius: 999px; padding: 0.15rem 0.6rem; font-size: 0.8rem; }
        .circles-list-body { padding: 0.75rem; display: flex; flex-direction: column; gap: 0.6rem; overflow-y: auto; }
        .circles-card { border: 1px solid #E5E7EB; border-radius: 12px; padding: 0.7rem; display: flex; flex-direction: column; gap: 0.5rem; }
        .circles-card.selected { border-color: #2E7D32; box-shadow: 0 0 0 2px rgba(46, 125, 50, 0.12); }
        .circles-card-main { display: flex; gap: 0.65rem; align-items: flex-start; background: none; border: none; padding: 0; text-align: left; cursor: pointer; color: inherit; }
        .circles-avatar { width: 38px; height: 38px; border-radius: 10px; background: linear-gradient(135deg, #2E7D32, #66BB6A); color: white; display: grid; place-items: center; font-weight: 700; flex-shrink: 0; }
        .circles-card-copy { display: flex; flex-direction: column; gap: 0.15rem; min-width: 0; }
        .circles-card-copy strong { color: #111827; font-size: 0.92rem; }
        .circles-meta { color: #6B7280; font-size: 0.78rem; }
        .circles-desc { color: #4B5563; font-size: 0.8rem; line-height: 1.35; }
        .circles-card-actions { display: flex; justify-content: flex-end; }
        .circles-join { background: #2E7D32; color: white; border: none; border-radius: 8px; padding: 0.4rem 0.85rem; font-weight: 600; font-size: 0.82rem; cursor: pointer; }
        .circles-join:disabled { background: #D1D5DB; cursor: not-allowed; }
        .circles-badge { font-size: 0.78rem; font-weight: 600; border-radius: 999px; padding: 0.2rem 0.65rem; }
        .circles-badge-joined { background: #E8F5E9; color: #2E7D32; }
        .circles-note { color: #6B7280; font-size: 0.88rem; margin: 0.5rem; }
        .circles-note-error { color: #B91C1C; display: flex; flex-direction: column; gap: 0.5rem; align-items: flex-start; }
        .circles-secondary { background: #F3F4F6; border: none; border-radius: 8px; padding: 0.4rem 0.8rem; cursor: pointer; font-weight: 600; }
        .circles-chat-header { padding: 1rem 1.25rem; border-bottom: 1px solid #E5E7EB; }
        .circles-chat-header h2 { margin: 0; font-size: 1.05rem; color: #111827; }
        .circles-chat-header p { margin: 0.15rem 0 0; font-size: 0.8rem; color: #6B7280; }
        .circles-notice { margin: 0.75rem 1.25rem 0; padding: 0.6rem 0.85rem; border-radius: 10px; background: #FEF3C7; color: #92400E; font-size: 0.85rem; }
        .circles-messages { flex: 1; overflow-y: auto; padding: 1.25rem; display: flex; flex-direction: column; gap: 1rem; min-height: 260px; }
        .circles-empty, .circles-empty-state { color: #6B7280; font-size: 0.9rem; text-align: center; margin: auto; padding: 2rem; }
        .circles-empty-state h2 { margin: 0 0 0.35rem; color: #111827; font-size: 1.05rem; }
        .circles-message { display: flex; gap: 0.65rem; max-width: 85%; }
        .circles-message-avatar { width: 32px; height: 32px; border-radius: 50%; background: #E5E7EB; color: #4B5563; display: grid; place-items: center; font-weight: 700; font-size: 0.8rem; flex-shrink: 0; }
        .circles-message-body { display: flex; flex-direction: column; gap: 0.25rem; min-width: 0; }
        .circles-message-top { display: flex; gap: 0.5rem; align-items: baseline; font-size: 0.8rem; color: #6B7280; }
        .circles-message-top strong { color: #111827; }
        .circles-bubble { margin: 0; background: #F3F4F6; color: #111827; padding: 0.7rem 0.95rem; border-radius: 14px; border-top-left-radius: 4px; font-size: 0.92rem; line-height: 1.45; word-wrap: break-word; }
        .circles-flag { display: inline-block; margin-left: 0.5rem; background: #FEE2E2; color: #991B1B; font-size: 0.7rem; font-weight: 600; padding: 0.1rem 0.45rem; border-radius: 999px; }
        .circles-input-area { border-top: 1px solid #E5E7EB; padding: 0.85rem 1.25rem 1rem; }
        .circles-input-wrap { display: flex; gap: 0.6rem; align-items: flex-end; background: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 12px; padding: 0.45rem; }
        .circles-textarea { flex: 1; border: none; background: transparent; resize: none; outline: none; font-family: inherit; font-size: 0.93rem; padding: 0.45rem; max-height: 120px; }
        .circles-send { background: #2E7D32; color: white; border: none; border-radius: 9px; padding: 0.55rem 0.95rem; font-weight: 600; cursor: pointer; }
        .circles-send:disabled { background: #D1D5DB; cursor: not-allowed; }
        .circles-rule-note { margin: 0.45rem 0 0; font-size: 0.75rem; color: #6B7280; }
        .circles-readonly { border-top: 1px solid #E5E7EB; padding: 1rem 1.25rem; display: flex; flex-direction: column; gap: 0.35rem; align-items: flex-start; background: #F9FAFB; font-size: 0.86rem; color: #4B5563; }
        .circles-readonly strong { color: #111827; }
        @media (max-width: 860px) {
          .circles-workspace { grid-template-columns: 1fr; padding: 0.75rem; }
          .circles-list { max-height: 45vh; }
        }
      `}</style>
    </main>
  );
};

export default PeerCircle;
