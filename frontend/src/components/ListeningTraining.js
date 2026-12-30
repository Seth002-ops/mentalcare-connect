import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { API_URL } from '../config';
import { apiFetch } from '../utils/apiHelper';

const ListeningTraining = () => {
  const navigate = useNavigate();
  const [questions, setQuestions] = useState([]);
  const [passScore, setPassScore] = useState(4);
  const [answers, setAnswers] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState(null);

  useEffect(() => {
    let active = true;
    const loadQuiz = async () => {
      setLoading(true);
      setError('');
      try {
        const res = await apiFetch(`${API_URL}/circles/training/quiz`);
        if (!res.ok) {
          throw new Error('We could not load the training quiz. Please try again.');
        }
        const data = await res.json();
        if (!active) return;
        setQuestions(Array.isArray(data.questions) ? data.questions : []);
        setPassScore(data.pass_score || 4);
      } catch (err) {
        if (active) setError(err.message || 'We could not load the training quiz. Please try again.');
      } finally {
        if (active) setLoading(false);
      }
    };
    loadQuiz();
    return () => {
      active = false;
    };
  }, []);

  const allAnswered = questions.length > 0 && questions.every((q) => answers[String(q.id)]);

  const submitQuiz = async () => {
    if (!allAnswered || submitting) return;
    setSubmitting(true);
    setError('');
    try {
      const res = await apiFetch(`${API_URL}/circles/training/submit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ answers }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not submit the quiz.');
      }
      setResult(data);
    } catch (err) {
      setError(err.message || 'Could not submit the quiz.');
    } finally {
      setSubmitting(false);
    }
  };

  const tryAgain = () => {
    setResult(null);
    setAnswers({});
  };

  return (
    <main className="training-page">
      <header className="training-topbar">
        <Link className="training-brand" to="/dashboard">
          <span className="training-brand-mark" aria-hidden="true">A</span>
          <span>Afya Connect</span>
        </Link>
        <Link className="training-back" to="/circles">Back to circles</Link>
      </header>

      <section className="training-card">
        <h1>Listening Training</h1>
        <p className="training-lead">
          Peer Support Circles are safe, moderated group chats. Pass this short quiz
          before you join a circle. You need {passScore} correct answers out of {questions.length || 5}.
        </p>

        {loading ? (
          <p role="status">Loading quiz...</p>
        ) : result ? (
          <div className={`training-result${result.passed ? ' passed' : ' failed'}`}>
            <h2>{result.passed ? 'You passed Listening Training' : 'Not passed yet'}</h2>
            <p>
              Score: {result.score} / {result.total}
            </p>
            {result.passed ? (
              <>
                <p>You can now join a circle for your university.</p>
                <button type="button" className="training-primary" onClick={() => navigate('/circles')}>
                  Go to circles
                </button>
              </>
            ) : (
              <>
                <p>Review the answers and try again.</p>
                <button type="button" className="training-primary" onClick={tryAgain}>
                  Try again
                </button>
              </>
            )}
          </div>
        ) : (
          <>
            {error && <p className="training-error" role="alert">{error}</p>}
            <ol className="training-questions">
              {questions.map((q) => (
                <li key={q.id}>
                  <p className="training-question">{q.question}</p>
                  <div className="training-options">
                    {q.options.map((option) => (
                      <label key={option.id} className="training-option">
                        <input
                          type="radio"
                          name={`question-${q.id}`}
                          value={option.id}
                          checked={answers[String(q.id)] === option.id}
                          onChange={() =>
                            setAnswers((prev) => ({ ...prev, [String(q.id)]: option.id }))
                          }
                        />
                        <span>{option.text}</span>
                      </label>
                    ))}
                  </div>
                </li>
              ))}
            </ol>
            <button
              type="button"
              className="training-primary"
              onClick={submitQuiz}
              disabled={!allAnswered || submitting}
            >
              {submitting ? 'Submitting...' : 'Submit quiz'}
            </button>
          </>
        )}
      </section>

      <style>{`
        .training-page { min-height: 100vh; background: #F9FAFB; font-family: 'Plus Jakarta Sans', sans-serif; }
        .training-topbar { display: flex; justify-content: space-between; align-items: center; padding: 1rem 1.5rem; background: white; border-bottom: 1px solid #E5E7EB; }
        .training-brand { display: flex; align-items: center; gap: 0.5rem; text-decoration: none; color: #111827; font-weight: 700; }
        .training-brand-mark { width: 30px; height: 30px; border-radius: 8px; background: #2E7D32; color: white; display: grid; place-items: center; }
        .training-back { color: #2E7D32; text-decoration: none; font-weight: 600; font-size: 0.9rem; }
        .training-card { max-width: 720px; margin: 2rem auto; background: white; border: 1px solid #E5E7EB; border-radius: 16px; padding: 1.75rem; }
        .training-card h1 { margin: 0 0 0.35rem; font-size: 1.4rem; color: #111827; }
        .training-lead { color: #4B5563; font-size: 0.92rem; line-height: 1.5; }
        .training-questions { list-style: none; padding: 0; margin: 1.25rem 0; display: flex; flex-direction: column; gap: 1.25rem; counter-reset: q; }
        .training-questions > li { counter-increment: q; }
        .training-question { font-weight: 600; color: #111827; margin: 0 0 0.5rem; }
        .training-question::before { content: counter(q) ". "; color: #2E7D32; }
        .training-options { display: flex; flex-direction: column; gap: 0.4rem; }
        .training-option { display: flex; gap: 0.6rem; align-items: flex-start; padding: 0.55rem 0.75rem; border: 1px solid #E5E7EB; border-radius: 10px; cursor: pointer; font-size: 0.9rem; color: #374151; }
        .training-option:hover { border-color: #2E7D32; }
        .training-primary { background: #2E7D32; color: white; border: none; border-radius: 10px; padding: 0.65rem 1.2rem; font-weight: 600; cursor: pointer; font-size: 0.92rem; }
        .training-primary:disabled { background: #D1D5DB; cursor: not-allowed; }
        .training-error { color: #B91C1C; font-size: 0.9rem; }
        .training-result h2 { margin: 0 0 0.4rem; font-size: 1.15rem; }
        .training-result.passed h2 { color: #2E7D32; }
        .training-result.failed h2 { color: #B45309; }
      `}</style>
    </main>
  );
};

export default ListeningTraining;
