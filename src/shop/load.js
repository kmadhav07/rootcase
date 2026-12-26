// New customers arrive at a constant rate, however slow the answers are, and however many
// others try again. capture.py runs it.
import { sleep } from 'k6';
import http from 'k6/http';
import { Counter } from 'k6/metrics';
import { scenario } from 'k6/execution';

// These numbers are assumptions about people, not measurements.
const ATTEMPTS = 3; // Most people give up after a few errors, and the load stays limited.
// Seconds to read the message and press "Pay" again. Everybody takes their own time, so
// an outage does not end in one big wave.
const SHORTEST_PAUSE = 2;
const LONGEST_PAUSE = 5;
// Nobody waits longer than this for an answer. Then the customer sees an error.
const PATIENCE = 10;
const LONGEST_VISIT = ATTEMPTS * PATIENCE + (ATTEMPTS - 1) * LONGEST_PAUSE;

const rate = Number(__ENV.RATE);
// Each customer keeps one k6 user busy. With fewer users, new customers would not arrive.
const users = Number(__ENV.USERS) || rate * (LONGEST_VISIT + 1);
const cutoff = Number(__ENV.CUTOFF_MS);
// For some seconds, this many customers a second come on top.
const spike = Number(__ENV.SPIKE_RATE || 0);
const customers = new Counter('customers');
// These two count attempts, not customers.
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
      rate,
      timeUnit: '1s',
      duration: `${__ENV.SECONDS}s`,
      preAllocatedVUs: users,
      gracefulStop: '15s', // Requests that are open at the cutoff may still finish.
    },
  },
};
if (spike) {
  options.scenarios.spike = {
    ...options.scenarios.checkouts,
    rate: spike,
    startTime: `${__ENV.SPIKE_AFTER}s`,
    duration: `${__ENV.SPIKE_SECONDS}s`,
    preAllocatedVUs: spike * 5, // Only for a shop that answers quickly.
  };
}

export default function () {
  if (Date.now() >= cutoff) {
    notSent.add(1); // k6 started late. The cutoff ends the window, not k6's own clock.
    return;
  }
  // Each scenario counts from 0, but every customer needs a number of their own.
  const number = scenario.iterationInTest + (scenario.name === 'spike' ? 1000000 : 0);
  const checkout = {
    customer_id: `customer-${number}`,
    checkout_key: `checkout-${number}`,
    amount_minor: 1000 + number, // Its own amount, so the ledger can be checked alone.
    currency: number % 7 === 3 ? 'USD' : 'INR',
    card: number % 25 === 12 ? 'test_declined' : 'test_ok',
  };
  customers.add(1);
  for (let attempt = 1; ; attempt += 1) {
    const status = pay(checkout);
    // Paid, declined and "this input is wrong" are answers. Status 0 is no answer.
    const isError = status === 0 || status >= 500;
    if (!isError || attempt === ATTEMPTS) return;
    sleep(SHORTEST_PAUSE + Math.random() * (LONGEST_PAUSE - SHORTEST_PAUSE));
    if (Date.now() >= cutoff) return;
  }
}

function pay(checkout) {
  const began = Date.now() / 1000;
  const answer = http.post(`${__ENV.ORDERS}/checkout`, JSON.stringify(checkout), {
    headers: { 'Content-Type': 'application/json' },
    timeout: `${PATIENCE}s`,
  });
  const ended = Date.now() / 1000;
  (ended * 1000 < cutoff ? finished : open).add(1);
  (statuses[answer.status] || other).add(1);
  // What this customer saw, for the independent check. The amount says who it was.
  const { amount_minor } = checkout;
  console.log(JSON.stringify({ amount_minor, began, ended, status: answer.status }));
  return answer.status;
}

export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  const seen = {};
  for (const name of Object.keys(data.metrics)) {
    if (name.startsWith('status_') && count(name)) seen[name.slice(7)] = count(name);
  }
  const summary = {
    customers: count('customers'),
    finished: count('finished'),
    open_at_cutoff: count('open_at_cutoff'),
    dropped: count('dropped_iterations'),
    not_sent: count('not_sent'),
    statuses: seen,
  };
  return { [__ENV.SUMMARY]: JSON.stringify(summary) };
}
