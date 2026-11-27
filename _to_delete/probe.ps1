$ua2='EquityResearchPlatform/1.0 (personal research tool)'
$p='https://www.saudiexchange.sa/wps/portal/saudiexchange/hidden/company-profile-main/!ut/p/z1/04_Sj9CPykssy0xPLMnMz0vMAfIjo8ziTR3NDIw8LAz83d2MXA0C3SydAl1c3Q0NvE30I4EKzBEKDMKcTQzMDPxN3H19LAzdTU31w8syU8v1wwkpK8hOMgUA-oskdg!!/?companySymbol=7010'
& curl.exe -s -L -A $ua2 --compressed -o probe-sa-profile.html -w "profile %{http_code} %{size_download}`n" $p
$s='https://www.saudiexchange.sa/tadawul.eportal.theme.helper/ThemeSearchUtilityServlet'
& curl.exe -s -L -A $ua2 --compressed -H 'Accept: application/json, text/javascript, */*; q=0.01' -H 'X-Requested-With: XMLHttpRequest' -H 'Referer: https://www.saudiexchange.sa/' -o probe-sa-search.out -w "search-xhr %{http_code} %{size_download}`n" $s
& curl.exe -s -L -A 'curl/8.9.1' --compressed -o probe-sa-search2.out -w "search-curlua %{http_code} %{size_download}`n" $s
& curl.exe -s -L -A 'curl/8.9.1' --compressed -o probe-egx2.out -w "egx-curlua %{http_code} %{size_download}`n" 'https://www.egx.com.eg/en/ListedStocks.aspx'
& curl.exe -s -L -A 'Mozilla/5.0' --compressed -o probe-egx.out -w "egx-moz %{http_code} %{size_download}`n" 'https://www.egx.com.eg/en/ListedStocks.aspx'
