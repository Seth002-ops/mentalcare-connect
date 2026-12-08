import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import Chat from '../components/Chat';
import { API_URL } from '../config';
import { apiFetch } from '../utils/apiHelper';
import './MessagesPage.css';

const getSessionDate = (value) => {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return { day: '', time: '' };
  }

  return {
    day: date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
    time: date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }),
  };
};

const MessagesPage = ({ user, userType }) => {
  const [conversations, setConversations] = useState([]);
  const [activeRoomId, setActiveRoomId] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;

    const fetchConversations = async () => {
      setLoading(true);
      setLoadError('');

      try {
        const response = await apiFetch(`${API_URL}/bookings/me`);
        if (!response.ok) {
          throw new Error(
            response.status === 401
              ? 'Your session has expired. Sign in again to view your conversations.'
              : 'We could not load your conversations. Please try again.'
          );
        }

        const bookings = await response.json();
        if (!Array.isArray(bookings)) {
          throw new Error('The conversation list could not be read. Please try again.');
        }

        const ignoredStatuses = new Set(['cancelled', 'canceled', 'rejected', 'declined']);
        const nextConversations = bookings
          .filter((booking) => !ignoredStatuses.has(String(booking.status || '').toLowerCase()))
          .map((booking) => {
            const name =
              userType === 'client'
                ? booking.therapist_name
                : booking.client_name;
            const scheduled = getSessionDate(booking.scheduled_time);

            return {
              id: booking.id,
              roomId: booking.id,
              name: name || (userType === 'client' ? 'Therapist' : 'Client'),
              avatar:
                userType === 'client'
                  ? booking.therapist_profile_photo_url || booking.therapist_avatar_url
                  : booking.client_profile_photo_url || booking.client_avatar_url,
              lastMessage:
                String(booking.status || '').toLowerCase() === 'completed'
                  ? 'Past session conversation'
                  : 'Session scheduled',
              day: scheduled.day,
              time: scheduled.time,
              scheduledTime: booking.scheduled_time,
              sortTime: new Date(booking.scheduled_time).getTime() || 0,
            };
          })
          .sort((first, second) => second.sortTime - first.sortTime);

        if (active) setConversations(nextConversations);
      } catch (error) {
        if (active) {
          setLoadError(error.message || 'We could not load your conversations. Please try again.');
        }
      } finally {
        if (active) setLoading(false);
      }
    };

    fetchConversations();
    return () => {
      active = false;
    };
  }, [retry, userType]);

  const hasNoConversations = !loading && !loadError && conversations.length === 0;
  const hasErrorState = !loading && Boolean(loadError);
  const selectedConversation = conversations.find(
    (conversation) => conversation.roomId === activeRoomId
  );

  return (
    <main className="messages-page">
      <header className="messages-topbar">
        <Link className="messages-brand" to="/dashboard" aria-label="Afya Connect dashboard">
          <span className="messages-brand-mark" aria-hidden="true">A</span>
          <span>Afya Connect</span>
        </Link>
        <div className="messages-page-title">
          <h1>Messages</h1>
          <p>Private conversations with your care team</p>
        </div>
        <Link className="messages-back-link" to="/dashboard">Back to dashboard</Link>
      </header>

      <section
        className={`messages-workspace${activeRoomId ? ' has-active-chat' : ''}${hasNoConversations ? ' has-empty-state' : ''}${hasErrorState ? ' has-error-state' : ''}`}
        aria-label="Human chat conversations"
      >
        <aside className="messages-list">
          <div className="messages-list-heading">
            <div>
              <h2>Conversations</h2>
              <p>Your booked sessions</p>
            </div>
            {!loading && conversations.length > 0 && (
              <span className="messages-count">{conversations.length}</span>
            )}
          </div>

          <div className="messages-conversation-list">
            {loading ? (
              <p className="messages-list-note" role="status">Loading conversations...</p>
            ) : loadError ? (
              <p className="messages-list-note messages-list-error">{loadError}</p>
            ) : conversations.length === 0 ? (
              <p className="messages-list-note">Your conversations will appear here after you book a session.</p>
            ) : (
              conversations.map((conversation) => {
                const selected = conversation.roomId === activeRoomId;
                const initial = conversation.name.trim().charAt(0).toUpperCase() || 'T';

                return (
                  <button
                    className={`messages-conversation${selected ? ' selected' : ''}`}
                    key={conversation.id}
                    type="button"
                    onClick={() => setActiveRoomId(conversation.roomId)}
                    aria-current={selected ? 'true' : undefined}
                  >
                    {conversation.avatar ? (
                      <img className="messages-avatar" src={conversation.avatar} alt="" />
                    ) : (
                      <span className="messages-avatar messages-avatar-initial" aria-hidden="true">
                        {initial}
                      </span>
                    )}
                    <span className="messages-conversation-copy">
                      <span className="messages-conversation-topline">
                        <strong>{conversation.name}</strong>
                        <time dateTime={conversation.scheduledTime}>
                          {conversation.day} at {conversation.time}
                        </time>
                      </span>
                      <span className="messages-preview">{conversation.lastMessage}</span>
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        <section className="messages-chat-pane" aria-label="Active conversation">
          {selectedConversation ? (
            <>
              <button
                className="messages-mobile-back"
                type="button"
                onClick={() => setActiveRoomId(null)}
              >
                Back to conversations
              </button>
              <Chat
                key={selectedConversation.roomId}
                roomId={String(selectedConversation.roomId)}
                user={user}
                userType={userType}
                embedded
              />
            </>
          ) : hasNoConversations ? (
            <div className="messages-empty-card">
              <div className="messages-empty-mark" aria-hidden="true">M</div>
              <h2>
                {userType === 'client'
                  ? 'No active conversations'
                  : 'No client conversations yet'}
              </h2>
              <p>
                {userType === 'client'
                  ? 'Browse therapists to start chatting securely. Your conversations will stay here.'
                  : 'Your conversations with clients will appear here after a session is booked.'}
              </p>
              {userType === 'client' ? (
                <Link className="messages-primary-action" to="/therapists">
                  Browse therapists
                </Link>
              ) : (
                <Link className="messages-secondary-action" to="/dashboard">
                  Return to dashboard
                </Link>
              )}
            </div>
          ) : loadError ? (
            <div className="messages-empty-card messages-error-card" role="alert">
              <h2>Conversations are unavailable</h2>
              <p>{loadError}</p>
              <button
                className="messages-primary-action"
                type="button"
                onClick={() => setRetry((value) => value + 1)}
              >
                Try again
              </button>
            </div>
          ) : (
            <div className="messages-select-state">
              <span className="messages-select-rule" aria-hidden="true" />
              <h2>Select a conversation</h2>
              <p>Choose a person from the list to continue your secure chat.</p>
            </div>
          )}
        </section>
      </section>
    </main>
  );
};

export default MessagesPage;
