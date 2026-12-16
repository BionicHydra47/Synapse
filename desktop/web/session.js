// Consume the launch fragment before any of the UI starts loading.
const api = (() => {
  const launch = location.hash.slice(1);
  if (location.hash) history.replaceState(null, '', '/');
  document.documentElement.toggleAttribute('data-synapse-launch', !!launch && !launch.startsWith('resume.'));
  document.documentElement.dataset.theme = sessionStorage.getItem('appearance') === 'ink' ? 'ink' : 'snow';
  const storage = 'synapse-page';
  if (launch) sessionStorage.removeItem(storage);
  let token = sessionStorage.getItem(storage);
  async function post(path, body, timeout) {
    let response;
    try {
      const headers = {'Content-Type':'application/json'};
      if (token) headers['X-Synapse-Session'] = token;
      const reply = await fetch('/api/' + path, {
        method:'POST', headers, body:JSON.stringify(body), signal:AbortSignal.timeout(timeout)
      });
      response = await reply.json();
    } catch {
      throw Object.assign(new Error('暂时连不上本机服务，请检查应用后重试。'), {code:'offline'});
    }
    if (!response.ok) throw Object.assign(new Error(response.message), {code:response.code});
    return response.data;
  }
  async function connect() {
    if (launch && !token) {
      const data = await post('session', {launch}, 6000);
      token = data.token;
      sessionStorage.setItem(storage, token);
    }
    if (!token) throw new Error('请从 Synapse 重新打开窗口。');
  }
  return {
    connect,
    action: body => post('action', body, body.op==='state' ? 3500 : 7000)
  };
})();
