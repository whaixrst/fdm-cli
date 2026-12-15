"""API workflow input binding."""

def patch(d,key,v):
    node,sep,field=key.partition('.inputs.')
    if not sep or field not in d[node]['inputs']:
        raise ValueError('Unknown workflow binding '+key)
    d[node]['inputs'][field]=v
