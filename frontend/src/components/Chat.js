import React, { useState, useEffect, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { stripEmoji } from '../utils/sanitizeText';
import { API_URL, WS_URL } from '../config';
import { useToast } from './ToastContext';
import { sanitizeInput } from '../utils/sanitize';
import { apiFetch } from '../utils/apiHelper';

// ============ ICONS ============
const IconVideo = () => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polygon points="23 7 16 12 23 17 23 7"></polygon><rect x="1" y="5" width="15" height="14" rx="2" ry="2"></rect></svg>;
const IconAudio = () => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"></path></svg>;
const IconSend = () => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>;
const IconLock = () => <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect><path d="M7 11V7a5 5 0 0 1 10 0v4"></path></svg>;
const IconCheckDouble = () => <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="18 7 13 12 10 9"></polyline><polyline points="22 10 17 15 14 12"></polyline></svg>;

const getTokenUserType = (token) => {
  if (!token) return null;

  try {
    const encodedPayload = token.split('.')[1];
    if (!encodedPayload) return null;
    const base64 = encodedPayload.replace(/-/g, '+').replace(/_/g, '/');
    const paddedBase64 = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=');
    const payload = JSON.parse(atob(paddedBase64));
    const userType = payload.user_type || payload.role;
    return userType === 'client' || userType === 'therapist' ? userType : null;
  } catch {
    return null;
  }
};

const Chat = ({ user, userType, roomId: providedRoomId, embedded = false }) => {
  const { roomId: routeRoomId } = useParams();
  const roomId = providedRoomId || routeRoomId;
  const authToken = localStorage.getItem('token');
  const tokenUserType = getTokenUserType(authToken);
  const currentUserType = tokenUserType || userType || localStorage.getItem('userType');
  const navigate = useNavigate();
  const { addToast } = useToast();

  // ============ STATE ============
  const [messages, setMessages] = useState([]);
  const [newMessage, setNewMessage] = useState('');
  const [otherUserName, setOtherUserName] = useState('Therapist');

  // Refs
  const messagesEndRef = useRef(null);
  const wsRef = useRef(null);
  const pcRef = useRef(null);
  const localStreamRef = useRef(null);
  const handleSignalRef = useRef(null);

  const clientIdRef = useRef(Math.random().toString(36).slice(2));
  const pollIntervalRef = useRef(null);

  const RTC_CONFIG = { iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] };

  // ============ 1. FETCH HUMAN MESSAGES (STABILIZED POLLING) ============
  useEffect(() => {
    let isMounted = true;

    const fetchMessages = async () => {
      const token = localStorage.getItem('token');
      if (!token || !roomId) return;

      try {
        const res = await apiFetch(`${API_URL}/messages/${roomId}`);

        if (!isMounted) return;

        if (res.ok) {
          const data = await res.json();
          const mapped = data.map(m => ({
            id: m.id,
            text: m.content,
            sender: m.sender_type,
            timestamp: new Date(m.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
            read: true
          }));

          // Only update if content actually changed to prevent flickering
          setMessages(prev => {
             if (JSON.stringify(prev.map(p=>p.id)) === JSON.stringify(mapped.map(m=>m.id))) {
                return prev;
             }
             return mapped;
          });
        } else if (res.status === 403 || res.status === 404) {
           // Stop polling on critical errors
           if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
           addToast("Access denied or Room not found.", "error");
           setTimeout(() => navigate('/dashboard'), 2000);
        }
      } catch (err) {
        console.error("Poll Error:", err);
      }
    };

    // Initial Fetch
    fetchMessages();

    // Start Interval ONLY once
    pollIntervalRef.current = setInterval(fetchMessages, 5000);

    // Cleanup
    return () => {
      isMounted = false;
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
    };
  }, [roomId, navigate, addToast]);

  // ============ 2. FETCH OTHER USER NAME ============
  useEffect(() => {
    const fetchOtherUser = async () => {
      const token = localStorage.getItem('token');
      if (!token || !roomId) return;

      try {
        const response = await apiFetch(`${API_URL}/bookings/${roomId}`);
        if (response.ok) {
          const booking = await response.json();
          const name = currentUserType === 'client' ? booking.therapist_name : booking.client_name;
          setOtherUserName(name || 'Support Team');
        }
      } catch (error) {
        console.error('Failed to fetch other user:', error);
      }
    };
    fetchOtherUser();
  }, [roomId, currentUserType]);

  // ============ 3. WEBSOCKET SIGNALING (ROBUST CONNECTION) ============
  useEffect(() => {
    const numericRoomId = Number(roomId);
    if (!authToken || !Number.isSafeInteger(numericRoomId) || numericRoomId <= 0) return;

    if (wsRef.current) {
      wsRef.current.close();
    }

    const wsUrl = `${WS_URL}/ws/${numericRoomId}?token=${encodeURIComponent(authToken)}`;

    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onerror = () => {
      if (process.env.NODE_ENV === 'development') {
        console.debug('Chat signaling is unavailable; text messaging remains available.');
      }
    };
    ws.onclose = (event) => {
      if (wsRef.current === ws) wsRef.current = null;
      if (event.code !== 1000 && event.code !== 1008 && process.env.NODE_ENV === 'development') {
        console.debug(`Chat signaling connection closed (${event.code}).`);
      }
    };

    ws.onmessage = (event) => {
      try {
        const raw = String(event.data).replace(/^room:\d+:/, '');
        const msg = JSON.parse(raw);

        // Ignore own signals
        if (!msg || msg.senderId === clientIdRef.current) return;

        handleSignalRef.current?.(msg);
      } catch (err) {
        console.error("WS Parse Error", err);
      }
    };

    return () => {
      if (ws.readyState < WebSocket.CLOSING) ws.close();
      if (wsRef.current === ws) wsRef.current = null;
    };
  }, [roomId, authToken]);

  // ============ 4. WEBRTC HELPERS ============
  const sendSignal = (msg) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ ...msg, senderId: clientIdRef.current }));
    }
  };

  const cleanupCall = (notify) => {
    if (notify) sendSignal({ type: 'call-end' });
    if (pcRef.current) { try { pcRef.current.close(); } catch (e) {} pcRef.current = null; }
    if (localStreamRef.current) { localStreamRef.current.getTracks().forEach(t => t.stop()); localStreamRef.current = null; }
  };

  const createPeerConnection = () => {
    const pc = new RTCPeerConnection(RTC_CONFIG);
    pc.onicecandidate = (e) => {
      if (e.candidate) sendSignal({ type: 'ice-candidate', candidate: e.candidate });
    };
    pc.ontrack = (e) => { /* Handle remote stream */ };
    pc.onconnectionstatechange = () => {
      if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) cleanupCall(false);
    };
    return pc;
  };

  const handleSignal = async (msg) => {
    switch (msg.type) {
      case 'call-offer':
        if (!navigator.mediaDevices?.getUserMedia) {
          addToast('Calling is not supported in this browser.', 'error');
          return;
        }
        try {
          const stream = await navigator.mediaDevices.getUserMedia({
            audio: true,
            video: msg.callType === 'video'
          });
          localStreamRef.current = stream;

          const pc = createPeerConnection();
          pcRef.current = pc;
          stream.getTracks().forEach(track => pc.addTrack(track, stream));
          await pc.setRemoteDescription(new RTCSessionDescription(msg.offer));

          const answer = await pc.createAnswer();
          await pc.setLocalDescription(answer);
          sendSignal({ type: 'call-answer', answer });
        } catch (error) {
          console.error('Failed to accept call:', error);
          cleanupCall(false);
          addToast('Unable to access the microphone or camera.', 'error');
        }
        break;
      case 'call-answer':
        if (pcRef.current && msg.answer) {
          try {
            await pcRef.current.setRemoteDescription(new RTCSessionDescription(msg.answer));
          } catch (error) {
            console.error('Failed to apply call answer:', error);
          }
        }
        break;
      case 'ice-candidate':
        if (pcRef.current && msg.candidate) {
          try { await pcRef.current.addIceCandidate(new RTCIceCandidate(msg.candidate)); } catch (e) {}
        }
        break;
      case 'call-end':
        cleanupCall(false);
        break;
      default:
        break;
    }
  };

  handleSignalRef.current = handleSignal;

  const startCall = async (type) => {
    if (!navigator.mediaDevices?.getUserMedia) {
      addToast('Calling is not supported in this browser.', 'error');
      return;
    }

    try {
      cleanupCall(false);
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: true,
        video: type === 'video'
      });

      localStreamRef.current = stream;

      const pc = createPeerConnection();
      pcRef.current = pc;
      stream.getTracks().forEach(track => pc.addTrack(track, stream));

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      sendSignal({ type: 'call-offer', offer, callType: type });
    } catch (error) {
      console.error('Failed to start call:', error);
      cleanupCall(false);
      addToast('Unable to access the microphone or camera.', 'error');
    }
  };

  // ============ 5. SEND HUMAN MESSAGE ============
  const sendMessage = async () => {
    const rawText = newMessage.trim();
    if (!rawText) return;

    const plainText = sanitizeInput(rawText);
    if (!plainText) return;

    const token = localStorage.getItem('token');
    if (!token) {
      addToast('Your session has expired. Please log in again.', 'error');
      return;
    }

    const senderType = getTokenUserType(token);
    if (!senderType) {
      addToast('Your session role could not be verified. Please sign in again.', 'error');
      return;
    }

    const numericRoomId = Number(roomId);
    if (!Number.isSafeInteger(numericRoomId) || numericRoomId <= 0) {
      console.error('Invalid chat room ID:', roomId);
      addToast('Invalid chat room.', 'error');
      return;
    }

    // Optimistic Update
    const tempMsg = {
      id: Date.now(),
      text: plainText,
      sender: senderType,
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      read: false
    };
    setMessages(prev => [...prev, tempMsg]);
    setNewMessage('');

    try {
      const response = await apiFetch(`${API_URL}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          room_id: numericRoomId,
          content: plainText,
          sender_type: senderType
        })
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : null;
        throw new Error(
          response.status === 401
            ? 'Your session has expired. Please log in again.'
            : detail || `HTTP Error ${response.status}`
        );
      }

      const timestamp = data.timestamp
        ? new Date(data.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
        : tempMsg.timestamp;
      setMessages((current) =>
        current.map((message) =>
          message.id === tempMsg.id
            ? { ...message, id: data.id, sender: senderType, timestamp, read: true }
            : message
        )
      );
    } catch (err) {
      if (err.message !== 'Your session has expired. Please log in again.') {
        console.error('Send message failed:', err);
      }
      addToast(`Failed to send: ${err.message}`, 'error');
      setMessages(prev => prev.filter(m => m.id !== tempMsg.id));
    }
  };

  // Auto-scroll helpers
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // ============ RENDER ============
  return (
    <div className={`chat-layout${embedded ? ' chat-layout-embedded' : ''}`}>
      {/* MAIN CHAT AREA */}
      <div className="chat-main">

        <header className="chat-header">
          <div className="chat-user-info">
            <div className="chat-avatar-circle">{otherUserName.charAt(0).toUpperCase()}</div>
            <div>
              <h2 className="chat-title">{otherUserName}</h2>
              <div className="chat-status-row">
                <span className="status-dot-online"></span>
                <span className="status-text">Online • Secure Channel</span>
              </div>
            </div>
          </div>

          <div className="chat-actions">
            <button onClick={() => startCall('video')} className="icon-btn"><IconVideo /></button>
            <button onClick={() => startCall('audio')} className="icon-btn"><IconAudio /></button>
          </div>
        </header>

        <div className="chat-messages-area">
          {messages.length === 0 && (
            <div className="empty-chat-state">
              <div className="empty-icon-box"><IconLock /></div>
              <p>This is the beginning of your secure conversation.</p>
            </div>
          )}

          {messages.map((message) => {
            const isMe = message.sender === currentUserType;
            return (
              <div key={message.id} className={`message-row ${isMe ? 'me' : 'them'}`}>
                {!isMe && <div className="msg-avatar">{otherUserName.charAt(0).toUpperCase()}</div>}
                <div className="msg-content-wrapper">
                  <div className={`bubble ${isMe ? 'bubble-me' : 'bubble-them'}`}>{message.text}</div>
                  <div className="msg-meta">
                    <span>{message.timestamp}</span>
                    {isMe && <IconCheckDouble />}
                  </div>
                </div>
                {isMe && <div className="msg-avatar me-avatar">{(user?.email?.charAt(0) || 'U').toUpperCase()}</div>}
              </div>
            );
          })}
          <div ref={messagesEndRef} />
        </div>

        <footer className="chat-input-area">
          <div className="input-wrapper">
            <textarea
              value={newMessage}
              onChange={(e) => setNewMessage(stripEmoji(e.target.value))}
              maxLength={2000}
              placeholder="Type a message..."
              rows="1"
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  sendMessage();
                }
              }}
              className="chat-textarea"
            />
            <button onClick={sendMessage} disabled={!newMessage.trim()} className="send-btn"><IconSend /></button>
          </div>
        </footer>
      </div>

      {/* Human chat presentation styles */}
      <style>{`
        .chat-layout { display: flex; height: 100vh; background: #F9FAFB; font-family: sans-serif; overflow: hidden; }
        .chat-layout-embedded { height: 100%; min-height: 0; }
        .chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
        .chat-header { background: white; padding: 1rem 1.5rem; border-bottom: 1px solid #E5E7EB; display: flex; justify-content: space-between; align-items: center; }
        .chat-user-info { display: flex; align-items: center; gap: 1rem; }
        .chat-avatar-circle { width: 42px; height: 42px; border-radius: 50%; background: linear-gradient(135deg, #2E7D32, #66BB6A); color: white; display: flex; align-items: center; justify-content: center; font-weight: 700; }
        .chat-title { margin: 0; font-size: 1.1rem; font-weight: 700; color: #111827; }
        .chat-status-row { display: flex; align-items: center; gap: 0.4rem; font-size: 0.8rem; color: #6B7280; }
        .status-dot-online { width: 8px; height: 8px; background: #10B981; border-radius: 50%; }
        .chat-actions { display: flex; gap: 0.5rem; }
        .icon-btn { width: 40px; height: 40px; border-radius: 10px; border: none; background: #F3F4F6; color: #4B5563; display: flex; align-items: center; justify-content: center; cursor: pointer; }
        .chat-messages-area { flex: 1; overflow-y: auto; padding: 2rem; display: flex; flex-direction: column; gap: 1.5rem; scroll-behavior: smooth; }
        .empty-chat-state { text-align: center; margin: auto; color: #9CA3AF; }
        .empty-icon-box { width: 60px; height: 60px; background: #F3F4F6; border-radius: 50%; display: flex; align-items: center; justify-content: center; margin: 0 auto 1rem; color: #6B7280; }
        .message-row { display: flex; gap: 0.75rem; max-width: 85%; }
        .message-row.me { align-self: flex-end; flex-direction: row-reverse; }
        .message-row.them { align-self: flex-start; }
        .msg-avatar { width: 32px; height: 32px; border-radius: 50%; background: #E5E7EB; color: #4B5563; display: flex; align-items: center; justify-content: center; font-size: 0.8rem; font-weight: 700; flex-shrink: 0; }
        .me-avatar { background: #2E7D32; color: white; }
        .msg-content-wrapper { display: flex; flex-direction: column; gap: 0.25rem; }
        .bubble { padding: 0.85rem 1.25rem; border-radius: 18px; font-size: 0.95rem; line-height: 1.5; word-wrap: break-word; box-shadow: 0 2px 5px rgba(0,0,0,0.05); }
        .bubble-me { background: linear-gradient(135deg, #2E7D32 0%, #1B5E20 100%); color: white; border-bottom-right-radius: 4px; }
        .bubble-them { background: white; color: #111827; border: 1px solid #E5E7EB; border-bottom-left-radius: 4px; }
        .msg-meta { font-size: 0.7rem; color: #9CA3AF; display: flex; align-items: center; gap: 0.3rem; padding: 0 0.5rem; }
        .message-row.me .msg-meta { justify-content: flex-end; }
        .chat-input-area { background: white; padding: 1rem 1.5rem; border-top: 1px solid #E5E7EB; }
        .input-wrapper { display: flex; align-items: flex-end; gap: 0.75rem; background: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 12px; padding: 0.5rem; }
        .input-wrapper:focus-within { border-color: #2E7D32; box-shadow: 0 0 0 3px rgba(46, 125, 50, 0.1); }
        .chat-textarea { flex: 1; border: none; background: transparent; resize: none; padding: 0.5rem; font-size: 0.95rem; outline: none; max-height: 120px; font-family: inherit; }
        .send-btn { width: 40px; height: 40px; border-radius: 10px; background: #2E7D32; color: white; border: none; display: flex; align-items: center; justify-content: center; cursor: pointer; }
        .send-btn:hover:not(:disabled) { transform: scale(1.05); }
        .send-btn:disabled { background: #D1D5DB; cursor: not-allowed; }
      `}</style>
    </div>
  );
};

export default Chat;