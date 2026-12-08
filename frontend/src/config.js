// src/config.js

export const API_URL = (process.env.REACT_APP_API_URL || 'http://localhost:8000').replace(
  /\/+$/,
  ''
);

export const WS_URL =
  process.env.REACT_APP_WS_URL ||
  (process.env.REACT_APP_API_URL
    ? process.env.REACT_APP_API_URL.replace(/^http/, 'ws').replace(/\/+$/, '')
    : 'ws://localhost:8000');

export const APP_NAME = 'Mental Care Connect';