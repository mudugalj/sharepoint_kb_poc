object Samples {
  def loadReport(reportId: String): String = fetchReport(reportId)
  def fetchReport(reportId: String): String = reportId
}
