/**
 * Мини-прокси для расписания БГУИЯ (Cloudflare Worker).
 *
 * Зачем: API университета требует заголовок X-Request-Origin, проверяет Origin
 * и не отдаёт CORS-заголовки, поэтому браузер не может читать его напрямую.
 * Этот воркер делает запрос со стороны сервера и добавляет CORS.
 *
 * Как развернуть (2 минуты, бесплатно):
 *  1. Откройте https://workers.cloudflare.com и войдите (можно через GitHub).
 *  2. Create application → Create Worker, назовите, например, bsufl-schedule.
 *  3. Вставьте этот код вместо примера и нажмите Deploy.
 *  4. Скопируйте адрес вида https://bsufl-schedule.<логин>.workers.dev
 *     и впишите его в config.json проекта в поле "liveUrl".
 */

const API = "http://timetable.bsufl.by/api/api/groupschedule";
const ORIGIN = "http://timetable.bsufl.by";

function base36(n) {
  return n.toString(36);
}

function academicRange() {
  const now = new Date();
  const year = now.getUTCMonth() >= 7 ? now.getUTCFullYear() : now.getUTCFullYear() - 1;
  // Захватываем и прошлый учебный год, чтобы в приложении работала история недель.
  return { start: `${year - 1}-08-01`, end: `${year + 1}-07-31` };
}

function withCors(response) {
  const headers = new Headers(response.headers);
  headers.set("Access-Control-Allow-Origin", "*");
  headers.set("Access-Control-Allow-Methods", "GET, OPTIONS");
  headers.set("Access-Control-Allow-Headers", "*");
  return new Response(response.body, { status: response.status, headers });
}

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") {
      return withCors(new Response(null, { status: 204 }));
    }
    if (request.method !== "GET") {
      return withCors(new Response("Method not allowed", { status: 405 }));
    }

    const params = new URL(request.url).searchParams;
    const idGroup = (params.get("idGroup") || "224003731").replace(/\D/g, "");
    if (!idGroup) {
      return withCors(new Response("Bad idGroup", { status: 400 }));
    }

    const range = academicRange();
    const startDate = params.get("startDate") || range.start;
    const endDate = params.get("endDate") || range.end;

    const target = new URL(API);
    target.searchParams.set("startDate", startDate);
    target.searchParams.set("endDate", endDate);
    target.searchParams.set("idGroup", idGroup);

    const now = Date.now();
    const headers = {
      "Accept": "application/json",
      "X-Request-Origin": ORIGIN,
      "X-Timestamp": String(now),
      "X-Request-Id": `${base36(now)}-${base36(Math.floor(Math.random() * 36 ** 8))}`,
      "Origin": ORIGIN,
      "Referer": `${ORIGIN}/`,
      "User-Agent": "Mozilla/5.0 (compatible; bsufl-schedule-worker/1.0)",
    };

    try {
      const response = await fetch(target.toString(), { headers });
      const body = await response.text();
      return withCors(new Response(body, {
        status: response.status,
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "public, max-age=120",
        },
      }));
    } catch (error) {
      return withCors(new Response(JSON.stringify({ error: String(error) }), {
        status: 502,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      }));
    }
  },
};
