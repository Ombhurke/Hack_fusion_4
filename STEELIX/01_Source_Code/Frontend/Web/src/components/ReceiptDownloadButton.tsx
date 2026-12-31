import React, { useState } from 'react'
import { Download } from 'lucide-react'
import { useLocale } from '../i18n/localeContextState'
import { downloadGrievanceReceipt, LokSunoApiError } from '../services/loksunoApi'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'
import { Button } from './ui/Button'

export type ReceiptButtonVariant = 'banner' | 'toolbar' | 'compact'

interface ReceiptDownloadButtonProps {
  trackingRef: string
  variant?: ReceiptButtonVariant
  onError?: (message: string | null) => void
}

export const ReceiptDownloadButton: React.FC<ReceiptDownloadButtonProps> = ({
  trackingRef,
  variant = 'compact',
  onError,
}) => {
  const { t } = useLocale()
  const [isDownloading, setIsDownloading] = useState(false)

  const handleClick = async () => {
    if (isDownloading) {
      return
    }
    setIsDownloading(true)
    onError?.(null)
    let objectUrl: string | null = null
    try {
      const { blob, filename } = await downloadGrievanceReceipt(trackingRef)
      objectUrl = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = objectUrl
      link.download = filename
      link.style.display = 'none'
      document.body.appendChild(link)
      link.click()
      link.remove()
    } catch (err) {
      const message =
        err instanceof LokSunoApiError && err.message.trim()
          ? err.message
          : t('grievanceDetail.downloadReceiptError')
      onError?.(message)
    } finally {
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl)
      }
      setIsDownloading(false)
    }
  }

  return (
    <Button
      data-support-target="citizen.download_receipt"
      variant={variant === 'compact' ? 'secondary' : 'primary'}
      size="sm"
      loading={isDownloading}
      loadingText={t('grievanceDetail.downloadingReceipt')}
      leadingIcon={
        <Download
          size={variant === 'compact' ? 14 : 15}
          strokeWidth={DEFAULT_ICON_STROKE}
        />
      }
      onClick={() => void handleClick()}
    >
      {t('grievanceDetail.downloadReceipt')}
    </Button>
  )
}
