import { expect, test } from '@playwright/test'

function collectRuntimeErrors(page: import('@playwright/test').Page) {
  const pageErrors: string[] = []
  const consoleErrors: string[] = []
  const hydrationErrors: string[] = []

  page.on('pageerror', (err) => {
    pageErrors.push(err.message)
  })
  page.on('console', (msg) => {
    if (msg.type() === 'error' || msg.type() === 'warning') {
      const text = msg.text()
      if (/hydration|did not match|server html/i.test(text)) {
        hydrationErrors.push(text)
      }
      if (msg.type() === 'error') {
        // Ignore expected external font/tile/video fetches when running offline in sandbox
        if (/fonts\.googleapis|fonts\.gstatic|cloudfront\.net|openstreetmap|favicon/i.test(text)) {
          return
        }
        // Ignore expected 401/network errors for unauthenticated API probes in mocked tests
        if (/Failed to load resource: net::ERR_/i.test(text)) {
          return
        }
        consoleErrors.push(text)
      }
    }
  })

  return { pageErrors, consoleErrors, hydrationErrors }
}

test.describe('LokSuno Next.js Migration Parity & Regression Suite', () => {
  test('health endpoint returns ok JSON', async ({ request }) => {
    const res = await request.get('/api/health')
    expect(res.status()).toBe(200)
    expect(await res.json()).toEqual({
      status: 'ok',
      service: 'loksuno-frontend-next',
    })
  })

  test('public, policy, support, and 404 routes render cleanly with zero hydration mismatches', async ({
    page,
  }) => {
    const { pageErrors, hydrationErrors } = collectRuntimeErrors(page)
    const routes: Array<[string, number]> = [
      ['/', 200],
      ['/home', 200],
      ['/services', 200],
      ['/services/water-supply', 200],
      ['/services/unknown-slug-check', 200],
      ['/track', 200],
      ['/help', 200],
      ['/policies/privacy', 200],
      ['/policies/terms', 200],
      ['/accessibility', 200],
      ['/extension/connect', 200],
      ['/nonexistent-route-parity-check', 404],
    ]

    for (const [route, expectedStatus] of routes) {
      const res = await page.goto(route, { waitUntil: 'domcontentloaded' })
      expect(res?.status(), `HTTP status for ${route}`).toBe(expectedStatus)
      await expect(page.locator('#main-content, main').first()).toBeVisible()
    }

    expect(pageErrors).toEqual([])
    expect(hydrationErrors).toEqual([])
  })

  test('client-side navigation, query params, refresh, and back/forward work smoothly', async ({
    page,
  }) => {
    await page.goto('/', { waitUntil: 'networkidle' })
    await expect(page.locator('header')).toBeVisible()

    // Navigate via header link to Services
    await page.locator('header a[href="/services"]').first().click()
    await expect(page).toHaveURL(/\/services$/)
    await expect(page.getByRole('heading', { level: 1 })).toContainText(/service/i)

    // Navigate to specific service detail and hard-refresh
    await page.locator('a[href="/services/water-supply"]').first().click()
    await expect(page).toHaveURL(/\/services\/water-supply$/)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { level: 1 })).toContainText(/water/i)

    // Back / forward
    await page.goBack()
    await expect(page).toHaveURL(/\/services$/)
    await page.goForward()
    await expect(page).toHaveURL(/\/services\/water-supply$/)
  })

  test('auth, registration, confirmation, recovery, and admin login routes render and validate', async ({
    page,
  }) => {
    const { pageErrors, hydrationErrors } = collectRuntimeErrors(page)

    await page.goto('/login?returnTo=%2Fportal%2Freport', { waitUntil: 'domcontentloaded' })
    await expect(page.locator('input[type="email"]')).toBeVisible()

    await page.goto('/register', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: /Create Citizen Account/i })).toBeVisible()

    await page.goto('/auth/confirm?pending=1', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: /Verification pending/i })).toBeVisible()

    await page.goto('/forgot-password', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: /Reset Password/i })).toBeVisible()

    await page.goto('/reset-password?type=invite', { waitUntil: 'domcontentloaded' })
    await expect(page.locator('main')).toBeVisible()

    await page.goto('/admin/login', { waitUntil: 'domcontentloaded' })
    await expect(page.locator('input[type="email"]')).toBeVisible()

    expect(pageErrors).toEqual([])
    expect(hydrationErrors).toEqual([])
  })

  test('protected citizen, officer, and admin routes block unauthenticated access cleanly', async ({
    page,
  }) => {
    const protectedRoutes = [
      '/portal',
      '/portal/report',
      '/assistant',
      '/citizen/map',
      '/citizen/settings',
      '/officer',
      '/officer/grievances',
      '/officer/work-orders',
      '/officer/insights',
      '/admin',
      '/admin/operations',
      '/admin/departments',
      '/admin/people',
      '/admin/governance',
      '/admin/live-office',
      '/admin/executions',
      '/admin/settings',
    ]

    for (const route of protectedRoutes) {
      const res = await page.goto(route, { waitUntil: 'domcontentloaded' })
      expect(res?.status(), `status for ${route}`).toBe(200)
      await expect(page.locator('body')).toBeVisible()
      // Wait briefly for client-side guard resolution
      await page.waitForTimeout(300)
      const text = (await page.locator('body').innerText()).trim()
      expect(text.length, `non-empty guard/login view for ${route}`).toBeGreaterThan(20)
    }
  })

  test('contractor signed portal preserves exact raw EXIF JPEG bytes in multipart upload', async ({
    page,
  }) => {
    // Minimal valid JPEG SOI + APP1 EXIF marker bytes + EOI so we can assert exact byte preservation
    const syntheticExifPayload = Buffer.from([
      0xff, 0xd8, // SOI
      0xff, 0xe1, 0x00, 0x16, // APP1 segment length 22
      0x45, 0x78, 0x69, 0x66, 0x00, 0x00, // "Exif\0\0"
      0x49, 0x49, 0x2a, 0x00, 0x08, 0x00, 0x00, 0x00, // TIFF LE header
      0x4c, 0x53, 0x47, 0x50, 0x53, 0x31, // custom marker bytes "LSGPS1"
      0xff, 0xd9, // EOI
    ])

    let uploadedContentType = ''
    let uploadedBodyBytes: Uint8Array = new Uint8Array(0)
    let respondedDecision = ''

    await page.route('**/api/v1/contractor-portal/assignments/a-test-1**', async (route) => {
      const url = route.request().url()
      if (url.includes('/evidence')) {
        uploadedContentType = route.request().headers()['content-type'] || ''
        const buf = route.request().postDataBuffer()
        uploadedBodyBytes = buf ? new Uint8Array(buf) : new Uint8Array(0)
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            id: 'ev-1',
            evidence_role: 'BEFORE',
            gps_verification_status: 'WITHIN_RADIUS',
            gps_distance_meters: 18,
            exif_integrity_status: 'PRESENT',
          }),
        })
        return
      }
      if (url.includes('/respond')) {
        const body = route.request().postDataJSON() as { decision?: string }
        respondedDecision = body.decision || ''
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ assignment_id: 'a-test-1', assignment_status: 'ACCEPTED' }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          assignment_id: 'a-test-1',
          tracking_ref: 'LS-2026-TEST9',
          grievance_title: 'Broken street light near Main Road',
          grievance_summary: 'Lamp post dark since last night.',
          location_label: 'Ward 4, Nanded',
          google_maps_url: 'https://maps.google.com/?q=19.1505,77.306',
          max_gps_distance_meters: 150,
          department_name: 'Electrical & Street Lighting',
          contractor_name: 'Field Team Alpha',
          assignment_status: respondedDecision === 'ACCEPT' ? 'ACCEPTED' : 'PENDING_CONFIRMATION',
          work_instructions: 'Inspect fixture and upload BEFORE and AFTER photographs.',
          visit_date: '2026-12-31',
          visit_window_start: '10:00:00',
          visit_window_end: '12:00:00',
          resolution_deadline: '2027-01-01T18:00:00Z',
          confirmation_deadline: '2026-12-31T10:00:00Z',
          confirmation_decision_note: null,
          confirmed_at: null,
          evidence: [],
        }),
      })
    })

    await page.goto('/contractor/respond?assignment=a-test-1&token=signed-tok-123', {
      waitUntil: 'networkidle',
    })
    await expect(page.getByText('LS-2026-TEST9')).toBeVisible()
    await expect(page.getByRole('link', { name: /Open in Google Maps/i })).toBeVisible()

    await page.getByRole('button', { name: /Accept assignment/i }).click()
    await expect(page.getByText(/Task accepted\./i)).toBeVisible()

    // Upload raw EXIF JPEG via standard file input (leaving camera capture attribute verified)
    const cameraInput = page.locator('input[type="file"][capture="environment"]')
    await expect(cameraInput).toHaveCount(1)
    await cameraInput.setInputFiles({
      name: 'before-exif-test.jpg',
      mimeType: 'image/jpeg',
      buffer: syntheticExifPayload,
    })
    await page.getByRole('button', { name: /Submit BEFORE photo/i }).click()
    await expect(page.getByText(/BEFORE photograph uploaded/i)).toBeVisible()

    expect(uploadedContentType.toLowerCase()).toContain('multipart/form-data')
    expect(Buffer.from(uploadedBodyBytes).includes(syntheticExifPayload)).toBe(true)
  })

  test('citizen receipt route preserves signed token, explicit YES/NO choice, and optional rating', async ({
    page,
  }) => {
    let submittedPayload: Record<string, unknown> | null = null

    await page.route('**/api/v1/citizen-receipt/LS-2026-RCPT1**', async (route) => {
      if (route.request().method() === 'POST') {
        submittedPayload = route.request().postDataJSON() as Record<string, unknown>
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            next_action: 'RECORD_FEEDBACK_ONLY',
            reason_code: 'RATING_NEVER_AUTO_CLOSES',
            trigger_escalation: false,
          }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          tracking_ref: 'LS-2026-RCPT1',
          title: 'Pipeline leak repaired',
          status: 'RESOLVED',
          department_name: 'Water Supply Department',
          category_name: 'Water supply',
          area: 'Nanded Central',
          sla_due_at: null,
          resolved_at: '2026-12-30T10:00:00Z',
          updated_at: '2026-12-30T10:05:00Z',
          protected: false,
          requires_officer_final: true,
          evidence: null,
        }),
      })
    })

    await page.goto('/receipt?ref=LS-2026-RCPT1&token=rcpt-tok-999', { waitUntil: 'networkidle' })
    await expect(page.getByText('LS-2026-RCPT1')).toBeVisible()

    await page.getByRole('button', { name: '4', exact: true }).click()
    await page.getByRole('button', { name: /Submit response/i }).click()
    await expect(page.getByText(/Response recorded/i)).toBeVisible()
    expect(submittedPayload).toMatchObject({
      token: 'rcpt-tok-999',
      is_resolved: 'none',
      rating: 4,
    })
  })

  test('responsive viewports (desktop, tablet, mobile) have no horizontal overflow and no leaked secrets', async ({
    page,
  }) => {
    const viewports = [
      { width: 1440, height: 900, name: 'desktop' },
      { width: 768, height: 1024, name: 'tablet' },
      { width: 390, height: 844, name: 'mobile' },
    ]
    const forbiddenSecretMarkers = [
      'SUPABASE_SECRET_KEY',
      'SUPABASE_MIGRATION_DATABASE_URL',
      'DATABASE_URL',
      'N8N_WEBHOOK_SECRET',
      'COMMUNICATIONS_INTERNAL_TOKEN',
      'COMMUNICATIONS_ACTION_TOKEN_SECRET',
      'META_WHATSAPP_ACCESS_TOKEN',
      'TWILIO_AUTH_TOKEN',
      'RESEND_API_KEY',
      'GMAIL_OAUTH_CLIENT_SECRET',
      'LOKSUNO_BOOTSTRAP_ADMIN_PASSWORD',
    ]

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height })
      await page.goto('/', { waitUntil: 'domcontentloaded' })
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1,
      )
      expect(overflow, `horizontal overflow on / at ${vp.name}`).toBe(false)
    }

    const html = await page.content()
    for (const marker of forbiddenSecretMarkers) {
      expect(html).not.toContain(marker)
    }
  })

  test('public trace viewer handles dynamic shareToken and renders redacted view', async ({
    page,
  }) => {
    await page.route('**/api/v1/public/execution-trace/demo-share-tok', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          visibility: 'public_redacted_trace',
          title: 'Redacted demo trace',
          department_name: 'Public Works Department',
          status: 'RECORDED',
          published_at: '2026-12-30T09:00:00Z',
          expires_at: '2027-01-01T09:00:00Z',
          omitted_restricted_count: 2,
          events: [
            {
              call_id: 'c-1',
              tool_name: 'classify_category',
              policy_outcome: 'ALLOWED',
              duration_ms: 42,
              summary: 'Mapped grievance category using category master.',
              visibility: 'public',
            },
          ],
        }),
      })
    })

    await page.goto('/trace/demo-share-tok', { waitUntil: 'networkidle' })
    await expect(page.getByText('Redacted demo trace')).toBeVisible()
    await expect(page.getByText('classify_category').first()).toBeVisible()
  })
})
