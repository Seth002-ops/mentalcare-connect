import React, { useEffect, useRef, useState } from 'react';
import { API_URL } from '../config';
import { useToast } from './ToastContext';

const IconAssistant = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3v3" />
    <rect x="4" y="7" width="16" height="13" rx="3" />
    <path d="M9 13h.01M15 13h.01M9 17h6M2 12h2M20 12h2" />
  </svg>
);

const IconClose = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="m18 6-12 12M6 6l12 12" />
  </svg>
);

const IconSend = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="m22 2-7 20-4-9-9-4Z" />
    <path d="M22 2 11 13" />
  </svg>
);

const AiChatSidebar = ({ isOpen, onClose }) => {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const messagesEndRef = useRef(null);
  const { addToast } = useToast();

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  useEffect(() => {
    if (!isOpen || historyLoaded) return undefined;

    let active = true;
    const token = localStorage.getItem('token');
    if (!token) {
      setHistoryLoaded(true);
      return undefined;
    }

    fetch(`${API_URL}/ai/history`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error('Could not load previous AI conversation.');
        }
        return response.json();
      })
      .then((history) => {
        if (active && Array.isArray(history)) {
          setMessages(
            history
              .filter((message) => ['user', 'assistant'].includes(message.role) && typeof message.content === 'string')
              .map(({ role, content }) => ({ role, content }))
          );
        }
      })
      .catch((error) => {
        if (active) {
          console.error('Failed to load AI chat history:', error);
          addToast('Previous AI messages could not be loaded.', 'error');
        }
      })
      .finally(() => {
        if (active) setHistoryLoaded(true);
      });

    return () => {
      active = false;
    };
  }, [addToast, historyLoaded, isOpen]);

  const sendMessage = async (text) => {
    const content = (text || input).trim();
    if (!content || loading) return;

    const token = localStorage.getItem('token');
    if (!token) {
      addToast('Please log in to use AI support.', 'error');
      return;
    }

    const userMessage = { role: 'user', content };
    const conversation = [...messages, userMessage];
    setMessages(conversation);
    setInput('');
    setLoading(true);

    try {
      const response = await fetch(`${API_URL}/ai/chat`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ messages: conversation }),
      });
      const data = await response.json();

      if (!response.ok) {
        const detail = Array.isArray(data.detail)
          ? data.detail.map((issue) => issue.msg).join(', ')
          : data.detail;
        throw new Error(detail || 'AI support is unavailable right now.');
      }

      const reply = data.message || data.response;
      if (typeof reply !== 'string' || !reply.trim()) {
        throw new Error('AI support returned an empty response. Please try again.');
      }

      setMessages((current) => [...current, { role: 'assistant', content: reply }]);
    } catch (error) {
      console.error('AI chat request failed:', error);
      addToast(error.message || 'AI support is unavailable right now.', 'error');
      setMessages((current) => current.filter((message) => message !== userMessage));
    } finally {
      setLoading(false);
    }
  };

  if (!isOpen) return null;

  return (
    <aside
      aria-label="AI support chat"
      style={{
        position: 'fixed',
        right: '1rem',
        bottom: '5.5rem',
        width: 'min(380px, calc(100vw - 2rem))',
        height: 'min(600px, calc(100vh - 7rem))',
        background: 'white',
        border: '1px solid #E5E7EB',
        borderRadius: '16px',
        boxShadow: '0 12px 40px rgba(0,0,0,0.18)',
        display: 'flex',
        flexDirection: 'column',
        zIndex: 1000,
      }}
    >
      <header style={{ padding: '1rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid #E5E7EB' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem' }}>
          <span style={{ color: '#2E7D32', display: 'flex' }}><IconAssistant /></span>
          <div>
            <strong style={{ display: 'block', color: '#111827' }}>Mecac Support AI</strong>
            <small style={{ color: '#6B7280' }}>Wellness support between sessions</small>
          </div>
        </div>
        <button type="button" onClick={onClose} aria-label="Close AI chat" style={{ background: 'none', border: 0, cursor: 'pointer', color: '#6B7280', display: 'flex' }}>
          <IconClose />
        </button>
      </header>

      <div style={{ flex: 1, overflowY: 'auto', padding: '1rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
        {!historyLoaded && <p style={{ color: '#6B7280', textAlign: 'center' }}>Loading your conversation...</p>}
        {historyLoaded && messages.length === 0 && (
          <p style={{ color: '#4B5563', textAlign: 'center', lineHeight: 1.5 }}>
            I am here to listen and offer support. What would you like to talk about?
          </p>
        )}
        {messages.map((message, index) => (
          <div
            key={`${index}-${message.role}`}
            style={{
              alignSelf: message.role === 'user' ? 'flex-end' : 'flex-start',
              maxWidth: '85%',
              padding: '0.7rem 0.9rem',
              borderRadius: '12px',
              lineHeight: 1.5,
              whiteSpace: 'pre-wrap',
              overflowWrap: 'anywhere',
              background: message.role === 'user' ? '#2E7D32' : '#F3F4F6',
              color: message.role === 'user' ? 'white' : '#111827',
            }}
          >
            {message.content}
          </div>
        ))}
        {loading && <p role="status" style={{ color: '#6B7280' }}>Thinking...</p>}
        <div ref={messagesEndRef} />
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          sendMessage();
        }}
        style={{ display: 'flex', gap: '0.5rem', padding: '0.75rem', borderTop: '1px solid #E5E7EB' }}
      >
        <input
          value={input}
          onChange={(event) => setInput(event.target.value)}
          aria-label="Message AI support"
          placeholder="Write a message..."
          style={{ flex: 1, minWidth: 0, padding: '0.65rem 0.75rem', border: '1px solid #D1D5DB', borderRadius: '8px' }}
        />
        <button type="submit" disabled={!input.trim() || loading} aria-label="Send message" style={{ width: '42px', border: 0, borderRadius: '8px', background: '#2E7D32', color: 'white', cursor: 'pointer', display: 'grid', placeItems: 'center' }}>
          <IconSend />
        </button>
      </form>
    </aside>
  );
};

export default AiChatSidebar;
