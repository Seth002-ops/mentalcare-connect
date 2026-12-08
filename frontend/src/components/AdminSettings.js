import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { API_URL } from '../config';

const AdminSettings = () => {
  const [config, setConfig] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    // Fetch current config
    fetch(`${API_URL}/admin/platform-config`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('token')}` }
    })
    .then(res => res.json())
    .then(data => {
      setConfig(data);
      setLoading(false);
    });
  }, []);

  const handleToggleMode = async () => {
    if (!window.confirm("Are you sure? Switching to LIVE mode requires valid Daraja credentials.")) return;

    const newMode = !config.is_production_mode;
    
    try {
      await axios.put(`${API_URL}/admin/platform-config`, {
        is_production_mode: newMode,
        // Keep other fields as is unless editing them too
        daraja_consumer_key: config.daraja_consumer_key,
        daraja_short_code: config.daraja_short_code,
        // ... other fields
      }, {
        headers: { Authorization: `Bearer ${localStorage.getItem('token')}` }
      });
      
      alert(`Switched to ${newMode ? 'LIVE' : 'SIMULATION'} Mode`);
      window.location.reload();
    } catch (err) {
      alert("Error updating config: " + err.response?.data?.detail);
    }
  };

  if (loading) return <p>Loading...</p>;

  return (
    <div style={{ padding: '2rem', maxWidth: '600px', margin: '0 auto' }}>
      <h2> Payment Gateway Settings</h2>
      
      <div style={{ marginBottom: '2rem', padding: '1rem', border: '1px solid #ddd', borderRadius: '8px' }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer' }}>
          <input 
            type="checkbox" 
            checked={config.is_production_mode} 
            onChange={handleToggleMode}
            disabled={!config.daraja_short_code} // Disable if no shortcode entered
          />
          <span>
            <strong>{config.is_production_mode ? 'LIVE MODE (Real Money)' : 'SIMULATION MODE (Test Only)'}</strong>
          </span>
        </label>
        {!config.daraja_short_code && (
          <p style={{ color: 'red', fontSize: '0.8rem', marginTop: '5px' }}>
             Enter your Paybill/Till Number below to enable Live Mode.
          </p>
        )}
      </div>

      {/* Inputs for Credentials */}
      <div style={{ display: 'grid', gap: '1rem' }}>
        <input placeholder="Daraja Consumer Key" value={config.daraja_consumer_key || ''} readOnly />
        <input placeholder="Daraja Shortcode (Paybill/Till)" value={config.daraja_short_code || ''} readOnly />
        <p style={{ fontSize: '0.8rem', color: '#666' }}>
          * To edit these values, contact your backend developer or update the database directly until an Edit Form is built.
        </p>
      </div>
    </div>
  );
};

export default AdminSettings;