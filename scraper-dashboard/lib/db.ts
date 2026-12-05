import { readFileSync } from "node:fs";
import mysql from "mysql2/promise";

// Aceita DB_SSL e o nome alternativo DB_USE_SSL.
const sslEnabled = /^(1|true|yes)$/i.test(
  (process.env.DB_SSL ?? process.env.DB_USE_SSL ?? "").trim(),
);

function readCa() {
  // DB_SSL_CA pode ser o conteúdo PEM ou o caminho do arquivo.
  const value = process.env.DB_SSL_CA?.trim();
  if (!value) return undefined;
  if (value.includes("BEGIN CERTIFICATE")) return value;
  try {
    return readFileSync(value, "utf8");
  } catch {
    return undefined;
  }
}

const ca = readCa();

const pool = mysql.createPool({
  host: process.env.DB_HOST,
  user: process.env.DB_USER,
  password: process.env.DB_PASSWORD,
  database: process.env.DB_NAME,
  port: Number(process.env.DB_PORT ?? 3306),
  waitForConnections: true,
  connectionLimit: 10,
  connectTimeout: 5000,
  ...(sslEnabled
    ? { ssl: { ...(ca ? { ca } : {}), rejectUnauthorized: true } }
    : {}),
});

export default pool;
