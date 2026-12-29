import axios from "axios";
const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "http://localhost:8000",
  timeout: 90000,
  headers: { "Content-Type": "application/json" },
});
api.interceptors.request.use(config => {
  const token = sessionStorage.getItem("ticketrouter_session");
  if (token) config.headers.Authorization = "Bearer " + token;
  return config;
});
api.interceptors.response.use(r => r, error => {
  if (error.response?.status === 401 && !error.config?.url?.includes("/auth/login") && !error.config?.url?.includes("/auth/google/") &&
      sessionStorage.getItem("ticketrouter_session")) {
    sessionStorage.removeItem("ticketrouter_session");
    window.dispatchEvent(new Event("ticketrouter-session-expired"));
  }
  return Promise.reject(error);
});
const get = async (path, params) => (await api.get(path, {params})).data;
const post = async (path, data) => (await api.post(path, data)).data;
const patch = async (path, data) => (await api.patch(path, data)).data;
export const getHealth = () => get("/health");
export const login = data => post("/api/auth/login", data);
export const register = data => post("/api/auth/register", data);
export const getGoogleConfig = () => get("/api/auth/google/config");
export const getGoogleChallenge = () => post("/api/auth/google/challenge", {});
export const googleLogin = credential => post("/api/auth/google/login", {credential});
export const getGoogleStatus = () => get("/api/auth/google/status");
export const googleLink = credential => post("/api/auth/google/link", {credential});
export const getMe = () => get("/api/auth/me");
export const logout = () => post("/api/auth/logout");
export const changePassword = data => post("/api/auth/password", data);
export const getDashboardSummary = (params={}) => get("/api/reports/summary",params);
export const getQueueReport = () => get("/api/reports/queues");
export const getTickets = (params={}) => get("/api/tickets",params);
export const createTicket = data => post("/api/tickets",data);
export const updateTicket = (id,data) => patch("/api/tickets/"+id,data);
export const deleteTicket = id => post("/api/tickets/"+id+"/delete",{});
export const restoreTicket = id => post("/api/tickets/"+id+"/restore",{});
export const purgeTicket = (id,confirmation) => post("/api/tickets/"+id+"/purge",{confirm_ticket_number:confirmation});
export const getNotifications = () => get("/api/notifications");
export const getHistory = id => get("/api/tickets/"+id+"/history");
export const getAgents = () => get("/api/agents");
export const createAgent = data => post("/api/agents",data);
export const getTeam = () => get("/api/reports/team");
export const getSettings = () => get("/api/settings");
export const saveSettings = data => patch("/api/settings",data);
export const errorMessage = e => {
  const detail = e.response?.data?.detail;
  return typeof detail === "string" ? detail : Array.isArray(detail) ?
    detail.map(d=>d.msg).join("; ") : e.message || "Request failed";
};
export default api;
