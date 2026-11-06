"""Training §46: viewer получает только установленные assets; расчёты не запускаются."""

from interface.test_web_security import server
from interface.test_web_security import login


def test_training_extension_is_session_protected_and_available_to_viewer(server):
    app, client = server
    module_url = '/api/extensions/training/training.js'
    assert client.get(module_url).status_code == 401
    app.state.auth.create_user('reader', 'reader-password-with-length', 'viewer')
    login(client, 'reader', 'reader-password-with-length')
    catalogue = client.get('/api/catalogue').json()
    extension = next(item for item in catalogue['web_extensions'] if item['name'] == 'training')
    assert extension['module'] == module_url
    assert extension['fragments'] == {'training-details': '/api/extensions/training/training-details.html'}
    html = client.get(extension['fragments']['training-details'])
    module = client.get(module_url)
    assert html.status_code == module.status_code == 200
    assert 'id="training-summary"' in html.text and 'id="training-jobs-summary"' in html.text
    assert 'export function install(host)' in module.text
    assert 'unsafe-inline' not in module.headers['content-security-policy']
    rejected = client.get('/api/extensions/training/private.json')
    assert rejected.status_code == 400 and rejected.json()['code'] == 'ARTIFACT_FORBIDDEN'
    assert 'id="extension-training-details"' in client.get('/').text
    assert client.get('/api/jobs').json() == []
