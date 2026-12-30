// Run only the local formatting nodes against synthetic inputs. No workflow or delivery nodes run.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { REF, PORTAL, map } = JSON.parse(fs.readFileSync(0, 'utf8'))
const templates = []
const node = data => ({ first: () => ({ json: data }) })
function render(name, event, resolved) {
  const file = path.join(__dirname, '../../n8n/workflows', name + '.json')
  const nodes = JSON.parse(fs.readFileSync(file, 'utf8')).nodes
  const code = nodes.find(n => n.parameters.jsCode).parameters.jsCode
  const result = vm.runInNewContext('(function(){' + code + '})()', {
    $: () => node(event), $input: node(resolved),
  }, { timeout: 1000 })[0].json
  const { text, html, subject } = result
  assert(text && html.includes('<table') && subject)
  return {text, html, subject, wa:'', note:'Optional n8n email workflow. Sample data only.'}
}

const base = { allowed:true, recipient_email:'demo@example.org', tracking_ref:REF,
  department_name:'Water Supply', recipient_name:'Citizen', deadline_at:'15 Jan 2027, 17:00 IST' }
for (const [language, label] of [['en','English'],['hi','हिन्दी'],['mr','मराठी']]) {
  for (const [kind, name] of Object.entries({
    acknowledgement:'Acknowledgement',assignment:'Department assigned',
    consultation:'Verify repair',decision:'Official decision',dispute:'Dispute',
    milestone:'Status update',private:'Private update'
  })) {
    const email = render('02_citizen_email_notifications', {
      recipient_type:'citizen',event_type:'citizen.' + kind,grievance:{status:'RESOLVED'}
    }, {...base, language, audience:'citizen', is_sensitive:kind==='private',
        action_links:{grievance:PORTAL}})
    assert(email.text.includes(PORTAL) && email.html.includes(PORTAL))
    assert(!email.html.includes('maps/search'))
    templates.push({...email,group:'Citizen email · '+label,name})
  }
}
for (const [file, name] of [['03_worker_assignment_email','Work assignment'],
                            ['11_field_personnel_communication','Field delegation']]) {
  const fields = {...base, assignment_id:'WO-2048',safe_summary:'Check water supply and record pressure.',
    action_links:{map,accept:'https://example.org/accept',decline:'https://example.org/decline',
      clarify:'https://example.org/clarify'}}
  const email = render(file, {}, fields)
  assert(email.text.includes(map) && email.html.includes('Open in Google Maps'))
  const redacted = render(file, {}, {...fields, identity_hiding:true, safe_summary:'Private assignment'})
  assert(!redacted.text.includes(map) && !redacted.html.includes('maps/search'))
  templates.push({...email,group:'Field email',name})
}
const officer = render('10_officer_staff_communication', {}, base)
templates.push({...officer,group:'Officer email',name:'Review required'})
process.stdout.write(JSON.stringify(templates))
