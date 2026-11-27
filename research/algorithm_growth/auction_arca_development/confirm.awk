BEGIN { FS="," }
$1==111 {
    all_crosses++
    if ($9 ~ /^6\r?$/) {
        key=$4 SUBSEP $6
        if (key in volume) { print "duplicate cross" > "/dev/stderr"; error=1; exit 1 }
        price[key]=$7
        volume[key]=$8
        event_time[key]=$3
        closing++
    }
    all[$4 SUBSEP $6]=1
}
$1==113 {
    corrections++
    key=$4 SUBSEP $6
    if (!(key in all)) unmatched++
    if (key in volume) volume[key]=$7
}
END {
    if (error) exit 1
    for (key in volume) if (volume[key]>0) {
        split(key,parts,SUBSEP)
        symbols[parts[1]]=1
        positive++
        shares+=volume[key]
        printf "row,%s,%s,%s,%s,%s\n", parts[1],parts[2],event_time[key],price[key],volume[key]
    }
    for (name in symbols) n++
    printf "counts,%d,%d,%d,%d,%d,%d,%d,%.0f\n", NR,all_crosses,closing,corrections,unmatched,positive,n,shares
}
