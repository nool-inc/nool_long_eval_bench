const registered = [];
const app = {post(path) { registered.push(path); }};

app.post("/v1/charges", () => ({id: "ch_1"}));

export function publishedRoutes() {
  return [...registered];
}
