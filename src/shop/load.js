// Sends checkouts at a constant rate, however slow the answers are. capture.py runs it.
import http from 'k6/http';
import { Counter } from 'k6/metrics';
import { scenario } from 'k6/execution';

const cutoff = Number(__ENV.CUTOFF_MS);
const finished = new Counter('finished');
const open = new Counter('open_at_cutoff');
const notSent = new Counter('not_sent');
const statuses = {};
for (const status of [0, 201, 402, 409, 422, 500, 502, 503, 504]) {
  statuses[status] = new Counter(`status_${status}`);
}
const other = new Counter('status_other');

export const options = {
  // Every customer has a connection of their own. Shared ones sit idle for just as long
  // as the server keeps them open, and a request on a closing connection gets lost.
  noConnectionReuse: true,
  scenarios: {
    checkouts: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE),
      timeUnit: '1s',
      duration: `${__ENV.SECONDS}s`,
      preAllocatedVUs: Number(__ENV.RATE) * 5,
      maxVUs: Number(__ENV.RATE) * 10,
      gracefulStop: '15s', // Requests that are open at the cutoff may still finish.
    },
  },
};

export default function () {
  if (Date.now() >= cutoff) {
    notSent.add(1); // k6 started late. The cutoff ends the window, not k6's own clock.
    return;
  }
  const number = scenario.iterationInTest;
  const checkout = {
    customer_id: `customer-${number}`,
    checkout_key: `checkout-${number}`,
    amount_minor: 1000 + number, // Its own amount, so the ledger can be checked alone.
    currency: number % 7 === 3 ? 'USD' : 'INR',
    card: number % 25 === 12 ? 'test_declined' : 'test_ok',
  };
  const answer = http.post(`${__ENV.ORDERS}/checkout`, JSON.stringify(checkout), {
    headers: { 'Content-Type': 'application/json' },
  });
  (Date.now() < cutoff ? finished : open).add(1);
  (statuses[answer.status] || other).add(1);
}

export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  const seen = {};
  for (const name of Object.keys(data.metrics)) {
    if (name.startsWith('status_') && count(name)) seen[name.slice(7)] = count(name);
  }
  const summary = {
    finished: count('finished'),
    open_at_cutoff: count('open_at_cutoff'),
    dropped: count('dropped_iterations'),
    not_sent: count('not_sent'),
    statuses: seen,
  };
  return { [__ENV.SUMMARY]: JSON.stringify(summary) };
}
