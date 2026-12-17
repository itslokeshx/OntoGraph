import { clean } from './utils';
const legacy = require('./legacy');

export class Service {
  handle(req) {
    const wrapped = (v) => clean(v);
    sharedOp(req);
    externalCall(req);
    legacy.convert(req);
    return this.finish(wrapped(req));
  }

  finish(val) {
    return val;
  }
}

export const runService = (req) => {
  const svc = new Service();
  return svc.handle(req);
};
